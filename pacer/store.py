"""Borrower + call-attempt store.

Production uses Postgres (RDS). The simulator uses SQLite in-memory with an
artificial await on every call to model network round-trips to the DB.
Timestamps are stored as ISO-8601 strings in IST.
"""
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional, Set, Tuple

from .clock import SimClock

DB_ROUNDTRIP_S = 0.02  # sim seconds per query (~20 ms)

SCHEMA = """
CREATE TABLE borrowers (
    id              INTEGER PRIMARY KEY,
    lender_id       TEXT NOT NULL,
    name            TEXT NOT NULL,
    phone           TEXT NOT NULL,
    amount_due      INTEGER NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',   -- pending | in_progress | done
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL,
    last_outcome    TEXT,
    claim_owner     TEXT,
    claim_until     TEXT,
    last_dial_started_at TEXT
);
CREATE TABLE call_attempts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    borrower_id INTEGER NOT NULL,
    attempt_no  INTEGER NOT NULL,
    started_at  TEXT NOT NULL,
    ended_at    TEXT,
    outcome     TEXT
);
CREATE TABLE vendor_start_limiter (
    id                  INTEGER PRIMARY KEY CHECK (id = 1),
    last_reserved_at    TEXT
);
INSERT INTO vendor_start_limiter (id, last_reserved_at) VALUES (1, NULL);
"""


@dataclass
class Borrower:
    id: int
    lender_id: str
    name: str
    phone: str
    amount_due: int
    status: str
    attempts: int
    next_attempt_at: str
    last_outcome: Optional[str]
    claim_owner: Optional[str] = None
    claim_until: Optional[str] = None
    last_dial_started_at: Optional[str] = None


class Store:
    def __init__(self, clock: SimClock):
        self.clock = clock
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    async def _rt(self):
        await self.clock.sleep(DB_ROUNDTRIP_S)

    async def reserve_vendor_start(
        self,
        borrower_id: int,
        owner: str,
        max_attempts: int,
        cooldown_seconds: int,
        lease_seconds: int,
        spacing_seconds: float,
    ) -> Tuple[str, datetime]:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            now = self.clock.now()
            now_text = now.isoformat()
            borrower = self.db.execute(
                "SELECT status, attempts, last_outcome, last_dial_started_at,"
                " claim_owner, claim_until FROM borrowers WHERE id = ?",
                (borrower_id,),
            ).fetchone()
            if not borrower:
                self.db.commit()
                return "stale", now
            if owner and (
                borrower["status"] != "in_progress"
                or borrower["claim_owner"] != owner
                or not borrower["claim_until"]
                or borrower["claim_until"] <= now_text
            ):
                self.db.commit()
                return "stale", now
            if borrower["last_outcome"] == "ptp":
                self.db.execute(
                    "UPDATE borrowers SET status = 'done', claim_owner = NULL,"
                    " claim_until = NULL WHERE id = ?",
                    (borrower_id,),
                )
                self.db.commit()
                return "ptp", now
            if borrower["status"] == "done" or borrower["attempts"] >= max_attempts:
                self.db.execute(
                    "UPDATE borrowers SET status = 'done', claim_owner = NULL,"
                    " claim_until = NULL WHERE id = ?",
                    (borrower_id,),
                )
                self.db.commit()
                return "closed", now
            if borrower["last_dial_started_at"] and borrower["last_dial_started_at"] > (
                now - timedelta(seconds=cooldown_seconds)
            ).isoformat():
                self.db.commit()
                return "blocked", now
            active_call = self.db.execute(
                "SELECT 1 FROM call_attempts WHERE borrower_id = ? AND ended_at IS NULL",
                (borrower_id,),
            ).fetchone()
            if active_call:
                self.db.commit()
                return "blocked", now

            row = self.db.execute(
                "SELECT last_reserved_at FROM vendor_start_limiter WHERE id = 1"
            ).fetchone()
            last_reserved_at = row["last_reserved_at"]
            if last_reserved_at:
                available_at = datetime.fromisoformat(last_reserved_at) + timedelta(
                    seconds=spacing_seconds
                )
                if now < available_at:
                    if owner:
                        self.db.execute(
                            "UPDATE borrowers SET claim_until = ? WHERE id = ?"
                            " AND claim_owner = ? AND claim_until > ?",
                            (
                                (now + timedelta(seconds=lease_seconds)).isoformat(),
                                borrower_id,
                                owner,
                                now_text,
                            ),
                        )
                    self.db.commit()
                    return "wait", available_at

            self.db.execute(
                "UPDATE vendor_start_limiter SET last_reserved_at = ? WHERE id = 1",
                (now_text,),
            )
            if owner:
                self.db.execute(
                    "UPDATE borrowers SET claim_until = ? WHERE id = ?"
                    " AND claim_owner = ? AND claim_until > ?",
                    (
                        (now + timedelta(seconds=lease_seconds)).isoformat(),
                        borrower_id,
                        owner,
                        now_text,
                    ),
                )
            attempt_no = borrower["attempts"] + 1
            self.db.execute(
                "UPDATE borrowers SET last_dial_started_at = ? WHERE id = ?",
                (now_text, borrower_id),
            )
            self.db.execute(
                "INSERT INTO call_attempts (borrower_id, attempt_no, started_at)"
                " VALUES (?, ?, ?)",
                (borrower_id, attempt_no, now_text),
            )
            self.db.commit()
            return "reserved", now
        except Exception:
            self.db.rollback()
            raise

    # ---- seeding -------------------------------------------------------
    def seed(self, rows: List[dict]) -> None:
        self.db.executemany(
            "INSERT INTO borrowers (id, lender_id, name, phone, amount_due, next_attempt_at)"
            " VALUES (:id, :lender_id, :name, :phone, :amount_due, :next_attempt_at)",
            rows,
        )
        self.db.commit()

    # ---- reads ---------------------------------------------------------
    async def get(self, borrower_id: int) -> Borrower:
        await self._rt()
        row = self.db.execute("SELECT * FROM borrowers WHERE id = ?", (borrower_id,)).fetchone()
        return Borrower(**dict(row))

    async def fetch_due(self, now: datetime, max_attempts: int, limit: int) -> List[Borrower]:
        await self._rt()
        rows = self.db.execute(
            "SELECT * FROM borrowers WHERE status = 'pending' AND next_attempt_at <= ?"
            " AND attempts < ? ORDER BY next_attempt_at, id LIMIT ?",
            (now.isoformat(), max_attempts, limit),
        ).fetchall()
        return [Borrower(**dict(r)) for r in rows]

    async def claim_due(
        self,
        now: datetime,
        max_attempts: int,
        limit: int,
        owner: str,
        lease_seconds: int,
    ) -> List[Borrower]:
        await self._rt()
        lease_until = (now + timedelta(seconds=lease_seconds)).isoformat()
        now_text = now.isoformat()

        self.db.execute("BEGIN IMMEDIATE")
        try:
            rows = self.db.execute(
                "SELECT * FROM borrowers WHERE"
                " ((status = 'pending' AND (claim_owner IS NULL OR claim_until IS NULL))"
                " OR (status = 'in_progress' AND claim_until <= ?))"
                " AND next_attempt_at <= ? AND attempts < ?"
                " AND (last_dial_started_at IS NULL OR last_dial_started_at <= ?)"
                " ORDER BY next_attempt_at, id LIMIT ?",
                (
                    now_text,
                    now_text,
                    max_attempts,
                    (now - timedelta(seconds=600)).isoformat(),
                    limit,
                ),
            ).fetchall()
            claimed = []
            for row in rows:
                cur = self.db.execute(
                    "UPDATE borrowers SET status = 'in_progress', claim_owner = ?, claim_until = ?"
                    " WHERE id = ? AND"
                    " ((status = 'pending' AND (claim_owner IS NULL OR claim_until IS NULL))"
                    " OR (status = 'in_progress' AND claim_until <= ?))"
                    " AND (last_dial_started_at IS NULL OR last_dial_started_at <= ?)",
                    (
                        owner,
                        lease_until,
                        row["id"],
                        now_text,
                        (now - timedelta(seconds=600)).isoformat(),
                    ),
                )
                if cur.rowcount == 1:
                    claimed.append(Borrower(**dict(row)))
                    claimed[-1].status = "in_progress"
                    claimed[-1].claim_owner = owner
                    claimed[-1].claim_until = lease_until
            self.db.commit()
            return claimed
        except Exception:
            self.db.rollback()
            raise

    # ---- writes --------------------------------------------------------
    async def mark_in_progress(self, borrower_id: int) -> None:
        await self._rt()
        self.db.execute("UPDATE borrowers SET status = 'in_progress' WHERE id = ?", (borrower_id,))
        self.db.commit()

    async def claim_is_current(self, borrower_id: int, owner: str, now: datetime) -> bool:
        await self._rt()
        row = self.db.execute(
            "SELECT status, claim_owner, claim_until FROM borrowers WHERE id = ?",
            (borrower_id,),
        ).fetchone()
        if not row or row["status"] != "in_progress" or row["claim_owner"] != owner:
            return False
        return bool(row["claim_until"] and row["claim_until"] > now.isoformat())

    async def renew_claim(
        self,
        borrower_id: int,
        owner: str,
        now: datetime,
        lease_seconds: int,
    ) -> bool:
        await self._rt()
        lease_until = (now + timedelta(seconds=lease_seconds)).isoformat()
        now_text = now.isoformat()
        cur = self.db.execute(
            "UPDATE borrowers SET claim_until = ?"
            " WHERE id = ? AND status = 'in_progress'"
            " AND claim_owner = ? AND claim_until > ?",
            (lease_until, borrower_id, owner, now_text),
        )
        self.db.commit()
        return cur.rowcount == 1

    async def pre_dial_allowed(
        self,
        borrower_id: int,
        owner: str,
        now: datetime,
        max_attempts: int,
        cooldown_seconds: int,
        reservation_at: Optional[datetime] = None,
    ) -> bool:
        await self._rt()
        now_text = now.isoformat()
        cutoff_text = (now - timedelta(seconds=cooldown_seconds)).isoformat()

        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute(
                "SELECT status, attempts, last_outcome, last_dial_started_at,"
                " claim_owner, claim_until FROM borrowers WHERE id = ?",
                (borrower_id,),
            ).fetchone()
            if not row:
                self.db.rollback()
                return False

            if row["status"] == "done":
                self.db.commit()
                return False
            if row["last_outcome"] == "ptp":
                self.db.commit()
                return False
            if row["attempts"] >= max_attempts:
                self.db.commit()
                return False
            if reservation_at:
                reservation_text = reservation_at.isoformat()
                active_reservation = self.db.execute(
                    "SELECT 1 FROM call_attempts WHERE borrower_id = ?"
                    " AND started_at = ? AND ended_at IS NULL",
                    (borrower_id, reservation_text),
                ).fetchone()
                if row["last_dial_started_at"] != reservation_text or not active_reservation:
                    self.db.commit()
                    return False
            elif row["last_dial_started_at"] and row["last_dial_started_at"] > cutoff_text:
                self.db.commit()
                return False
            if owner:
                if (
                    row["status"] != "in_progress"
                    or row["claim_owner"] != owner
                    or not row["claim_until"]
                    or row["claim_until"] <= now_text
                ):
                    self.db.commit()
                    return False

            self.db.commit()
            return True
        except Exception:
            self.db.rollback()
            raise

    async def cancel_dial_reservation(
        self,
        borrower_id: int,
        started_at: datetime,
    ) -> None:
        await self._rt()
        started_text = started_at.isoformat()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute(
                "DELETE FROM call_attempts WHERE borrower_id = ?"
                " AND started_at = ? AND ended_at IS NULL",
                (borrower_id, started_text),
            )
            self.db.execute(
                "UPDATE borrowers SET last_dial_started_at = NULL"
                " WHERE id = ? AND last_dial_started_at = ?",
                (borrower_id, started_text),
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    async def complete_dial_reservation(
        self,
        borrower_id: int,
        owner: str,
        started_at: datetime,
        ended_at: datetime,
        outcome: str,
        max_attempts: int,
        retryable_outcomes: Set[str],
        retry_base_minutes: int,
    ) -> int:
        await self._rt()
        started_text = started_at.isoformat()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            borrower = self.db.execute(
                "SELECT status, attempts, claim_owner FROM borrowers WHERE id = ?",
                (borrower_id,),
            ).fetchone()
            attempt = self.db.execute(
                "SELECT id, attempt_no FROM call_attempts WHERE borrower_id = ?"
                " AND started_at = ? AND ended_at IS NULL",
                (borrower_id, started_text),
            ).fetchone()
            if not borrower or not attempt:
                raise RuntimeError("active dial reservation not found")
            if borrower["status"] != "in_progress" or (
                owner and borrower["claim_owner"] != owner
            ):
                raise RuntimeError("dial reservation lease is no longer owned")

            attempt_no = attempt["attempt_no"]
            retry = outcome in retryable_outcomes and attempt_no < max_attempts
            next_attempt = (
                ended_at + timedelta(minutes=retry_base_minutes * max(attempt_no, 1))
                if retry
                else None
            )
            self.db.execute(
                "UPDATE call_attempts SET ended_at = ?, outcome = ? WHERE id = ?",
                (ended_at.isoformat(), outcome, attempt["id"]),
            )
            self.db.execute(
                "UPDATE borrowers SET attempts = attempts + 1, last_outcome = ?,"
                " status = ?, next_attempt_at = COALESCE(?, next_attempt_at),"
                " claim_owner = NULL, claim_until = NULL"
                " WHERE id = ?",
                (
                    outcome,
                    "pending" if retry else "done",
                    next_attempt.isoformat() if next_attempt else None,
                    borrower_id,
                ),
            )
            self.db.commit()
            return attempt_no
        except Exception:
            self.db.rollback()
            raise

    async def record_dial_start(self, borrower_id: int, started_at: datetime) -> None:
        await self._rt()
        self.db.execute(
            "UPDATE borrowers SET last_dial_started_at = ? WHERE id = ?",
            (started_at.isoformat(), borrower_id),
        )
        self.db.commit()

    async def clear_dial_start(self, borrower_id: int) -> None:
        await self._rt()
        self.db.execute(
            "UPDATE borrowers SET last_dial_started_at = NULL WHERE id = ?",
            (borrower_id,),
        )
        self.db.commit()

    async def increment_attempts(self, borrower_id: int) -> int:
        await self._rt()
        self.db.execute("UPDATE borrowers SET attempts = attempts + 1 WHERE id = ?", (borrower_id,))
        self.db.commit()
        return self.db.execute("SELECT attempts FROM borrowers WHERE id = ?", (borrower_id,)).fetchone()[0]

    async def insert_attempt(self, borrower_id: int, attempt_no: int, started_at: datetime) -> int:
        await self._rt()
        cur = self.db.execute(
            "INSERT INTO call_attempts (borrower_id, attempt_no, started_at) VALUES (?, ?, ?)",
            (borrower_id, attempt_no, started_at.isoformat()),
        )
        self.db.commit()
        return cur.lastrowid

    async def cancel_unplaced_attempt(self, borrower_id: int, attempt_id: int) -> None:
        await self._rt()
        self.db.execute("DELETE FROM call_attempts WHERE id = ?", (attempt_id,))
        self.db.execute(
            "UPDATE borrowers SET attempts = CASE WHEN attempts > 0 THEN attempts - 1 ELSE 0 END,"
            " last_dial_started_at = NULL WHERE id = ?",
            (borrower_id,),
        )
        self.db.commit()

    async def finish_attempt(self, attempt_id: int, ended_at: datetime, outcome: str) -> None:
        await self._rt()
        self.db.execute(
            "UPDATE call_attempts SET ended_at = ?, outcome = ? WHERE id = ?",
            (ended_at.isoformat(), outcome, attempt_id),
        )
        self.db.commit()

    async def schedule_retry(self, borrower_id: int, at: datetime, outcome: str) -> None:
        await self._rt()
        self.db.execute(
            "UPDATE borrowers SET status = 'pending', next_attempt_at = ?, last_outcome = ?,"
            " claim_owner = NULL, claim_until = NULL WHERE id = ?",
            (at.isoformat(), outcome, borrower_id),
        )
        self.db.commit()

    async def reschedule_for_window(
        self,
        borrower_id: int,
        at: datetime,
        owner: Optional[str] = None,
    ) -> None:
        await self._rt()
        owner_clause = " AND claim_owner = ? AND claim_until > ?" if owner else ""
        params = [at.isoformat(), borrower_id]
        if owner:
            params.extend((owner, self.clock.now().isoformat()))
        self.db.execute(
            "UPDATE borrowers SET status = 'pending', next_attempt_at = ?,"
            " claim_owner = NULL, claim_until = NULL WHERE id = ?" + owner_clause,
            params,
        )
        self.db.commit()

    async def release_if_in_progress(
        self,
        borrower_id: int,
        at: datetime,
        owner: Optional[str] = None,
    ) -> None:
        await self._rt()
        owner_clause = " AND claim_owner = ?" if owner else ""
        params = [at.isoformat(), borrower_id]
        if owner:
            params.append(owner)
        self.db.execute(
            "UPDATE borrowers SET status = 'pending', next_attempt_at = ?, last_outcome = "
            "CASE WHEN last_outcome IS NULL THEN 'timed_out' ELSE last_outcome END,"
            " claim_owner = NULL, claim_until = NULL "
            "WHERE id = ? AND status = 'in_progress'" + owner_clause
            + " AND NOT EXISTS (SELECT 1 FROM call_attempts"
            " WHERE call_attempts.borrower_id = borrowers.id AND ended_at IS NULL)",
            params,
        )
        self.db.commit()

    async def close(self, borrower_id: int, outcome: str) -> None:
        await self._rt()
        self.db.execute(
            "UPDATE borrowers SET status = 'done', last_outcome = ?,"
            " claim_owner = NULL, claim_until = NULL WHERE id = ?",
            (outcome, borrower_id),
        )
        self.db.commit()

    # ---- reporting (sync, used by sim only) ----------------------------
    def snapshot(self) -> List[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM borrowers").fetchall()]

    def attempts_snapshot(self) -> List[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM call_attempts").fetchall()]
