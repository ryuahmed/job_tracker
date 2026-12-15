import hashlib
import sqlite3
from pathlib import Path
from typing import List, Optional

from src.models import ApplicationStatus, EmailEvent, JobRecord


class SQLiteStore:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS sync_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS processed_emails (
                    message_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    detected_stage TEXT NOT NULL,
                    subject TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    company TEXT NOT NULL,
                    job_title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    tier TEXT NOT NULL DEFAULT 'Unranked',
                    applied_date TEXT,
                    last_update_date TEXT,
                    interview_date TEXT,
                    decision_date TEXT,
                    email_count INTEGER NOT NULL DEFAULT 0,
                    pdf_filename TEXT,
                    location TEXT,
                    gmail_thread_id TEXT,
                    notes TEXT DEFAULT ''
                );
            """)

    @staticmethod
    def make_job_id(company: str, job_title: str) -> str:
        norm = f"{company.strip().lower()}::{job_title.strip().lower()}"
        return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]

    def get_last_sync_epoch(self) -> Optional[int]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM sync_state WHERE key = 'last_gmail_sync_epoch'"
            ).fetchone()
            return int(row["value"]) if row else None

    def set_last_sync_epoch(self, epoch_ts: int) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sync_state (key, value) VALUES ('last_gmail_sync_epoch', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(epoch_ts),),
            )

    def is_email_processed(self, message_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM processed_emails WHERE message_id = ?", (message_id,)
            ).fetchone()
            return row is not None

    def record_email_and_upsert_job(self, event: EmailEvent) -> None:
        company = event.company_guess or "Unknown Company"
        title = event.role_guess or "Unknown Role"
        job_id = self.make_job_id(company, title)
        event_date = event.received_at.date().isoformat()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO processed_emails (message_id, thread_id, job_id, received_at, detected_stage, subject)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    event.message_id,
                    event.thread_id,
                    job_id,
                    event.received_at.isoformat(),
                    event.detected_stage.value,
                    event.subject,
                ),
            )

            existing = conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()

            if existing is None:
                applied_date = (
                    event_date if event.detected_stage == ApplicationStatus.APPLIED else None
                )
                interview_date = (
                    event_date if event.detected_stage == ApplicationStatus.INTERVIEW else None
                )
                decision_date = (
                    event_date
                    if event.detected_stage in (ApplicationStatus.OFFER, ApplicationStatus.REJECTED)
                    else None
                )
                conn.execute(
                    """
                    INSERT INTO jobs (
                        job_id, company, job_title, status, applied_date, last_update_date,
                        interview_date, decision_date, email_count, gmail_thread_id, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        job_id,
                        company,
                        title,
                        event.detected_stage.value,
                        applied_date,
                        event_date,
                        interview_date,
                        decision_date,
                        event.thread_id,
                        event.subject,
                    ),
                )
            else:
                new_count = existing["email_count"] + 1
                applied_date = existing["applied_date"] or (
                    event_date if event.detected_stage == ApplicationStatus.APPLIED else None
                )
                interview_date = (
                    event_date
                    if event.detected_stage == ApplicationStatus.INTERVIEW
                    else existing["interview_date"]
                )
                decision_date = (
                    event_date
                    if event.detected_stage in (ApplicationStatus.OFFER, ApplicationStatus.REJECTED)
                    else existing["decision_date"]
                )
                conn.execute(
                    """
                    UPDATE jobs SET
                        status = ?,
                        applied_date = ?,
                        last_update_date = ?,
                        interview_date = ?,
                        decision_date = ?,
                        email_count = ?,
                        gmail_thread_id = ?,
                        notes = ?
                    WHERE job_id = ?
                    """,
                    (
                        event.detected_stage.value,
                        applied_date,
                        event_date,
                        interview_date,
                        decision_date,
                        new_count,
                        event.thread_id,
                        event.subject,
                        job_id,
                    ),
                )

    def get_all_jobs(self) -> List[JobRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY last_update_date DESC"
            ).fetchall()
            return [JobRecord(**dict(r)) for r in rows]