import hashlib
import re
import sqlite3
from pathlib import Path
from typing import List, Optional

from src.models import ApplicationStatus, EmailEvent, JobRecord

STATUS_RANK = {
    ApplicationStatus.APPLIED.value: 1,
    ApplicationStatus.ASSESSMENT.value: 2,
    ApplicationStatus.INTERVIEW.value: 3,
    ApplicationStatus.OFFER.value: 4,
    ApplicationStatus.REJECTED.value: 4,
    # ApplicationStatus.WITHDRAWN.value: 4,
}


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
    def _normalize_company(company: str) -> str:
        norm = re.sub(r"[^a-z0-9]+", " ", company.lower()).strip()
        return norm

    @staticmethod
    def _normalize_role(role: str) -> str:
        norm = re.sub(r"\((m/w/d|w/m/d|f/m/d|all genders)\)", "", role, flags=re.IGNORECASE)
        norm = re.sub(r"[^a-z0-9]+", " ", norm.lower()).strip()
        return norm

    @classmethod
    def make_job_id(cls, company: str, job_title: str) -> str:
        norm = f"{cls._normalize_company(company)}::{cls._normalize_role(job_title)}"
        return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]

    @classmethod
    def _roles_compatible(cls, existing_title: str, incoming_title: str) -> bool:
        ex_norm = cls._normalize_role(existing_title)
        in_norm = cls._normalize_role(incoming_title)

        if not ex_norm or ex_norm == "unknown role":
            return True
        if not in_norm or in_norm == "unknown role":
            return True
        if ex_norm == in_norm or ex_norm in in_norm or in_norm in ex_norm:
            return True

        ex_tokens = set(ex_norm.split())
        in_tokens = set(in_norm.split())
        overlap = len(ex_tokens & in_tokens) / max(min(len(ex_tokens), len(in_tokens)), 1)
        return overlap >= 0.5

    def _find_matching_job(
        self,
        conn: sqlite3.Connection,
        thread_id: str,
        company: str,
        title: str,
    ) -> Optional[sqlite3.Row]:
        # 1. Exact Gmail thread match
        by_thread = conn.execute(
            "SELECT * FROM jobs WHERE gmail_thread_id = ? LIMIT 1",
            (thread_id,),
        ).fetchone()
        if by_thread is not None:
            return by_thread

        # 2. Exact deterministic job_id match
        exact_id = self.make_job_id(company, title)
        by_id = conn.execute(
            "SELECT * FROM jobs WHERE job_id = ?",
            (exact_id,),
        ).fetchone()
        if by_id is not None:
            return by_id

        # 3. Same company + compatible/unknown role (merges generic rejection emails!)
        norm_company = self._normalize_company(company)
        if norm_company and norm_company != "unknown company":
            candidates = conn.execute(
                "SELECT * FROM jobs ORDER BY last_update_date DESC"
            ).fetchall()
            for row in candidates:
                if self._normalize_company(row["company"]) == norm_company:
                    if self._roles_compatible(row["job_title"], title):
                        return row
                    
        # 4. Role-only match ONLY when one side has a known company and the other is Unknown Company
        norm_title = self._normalize_role(title)
        if norm_title and norm_title != "unknown role":
            candidates = conn.execute(
                "SELECT * FROM jobs ORDER BY last_update_date DESC"
            ).fetchall()
            for row in candidates:
                row_comp_unknown = self._normalize_company(row["company"]) == "unknown company"
                incoming_comp_unknown = norm_company == "unknown company"
                # XOR: exactly one must be Unknown Company (never merge two Unknown Company rows!)
                if row_comp_unknown ^ incoming_comp_unknown:
                    if self._roles_compatible(row["job_title"], title):
                        return row

        return None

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
        event_date = event.received_at.date().isoformat()
        incoming_status = event.detected_stage.value

        with self._connect() as conn:
            existing = self._find_matching_job(conn, event.thread_id, company, title)

            if existing is None:
                # Auto-number isolated portal receipts (StepStone #1, LinkedIn #1, etc.)
                comp_low = company.strip().lower()
                if comp_low in ("stepstone", "linkedin"):
                    label = "StepStone" if comp_low == "stepstone" else "LinkedIn"
                    count = conn.execute(
                        "SELECT COUNT(*) FROM jobs WHERE lower(company) LIKE ?",
                        (f"{comp_low}%",),
                    ).fetchone()[0]
                    company = f"{label} #{count + 1}"

                job_id = self.make_job_id(f"{company}_{event.message_id}", title) if comp_low in ("stepstone", "linkedin") else self.make_job_id(company, title)
            else:
                job_id = existing["job_id"]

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
                    incoming_status,
                    event.subject,
                ),
            )

            if existing is None:
                applied_date = event_date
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
                        incoming_status,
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

                # Keep the cleaner company/title if one side was "Unknown"
                best_company = (
                    company
                    if existing["company"] == "Unknown Company" and company != "Unknown Company"
                    else existing["company"]
                )
                best_title = (
                    title
                    if existing["job_title"] == "Unknown Role" and title != "Unknown Role"
                    else existing["job_title"]
                )

                # Lock Rejected permanently; if status is already not Applied, don't downgrade to Applied
                existing_status = existing["status"]
                if existing_status == "Rejected":
                    final_status = "Rejected"
                elif existing_status != "Applied" and incoming_status == "Applied":
                    final_status = existing_status
                else:
                    old_rank = STATUS_RANK.get(existing_status, 1)
                    new_rank = STATUS_RANK.get(incoming_status, 1)
                    final_status = incoming_status if new_rank >= old_rank else existing_status

                applied_date = existing["applied_date"] or event_date
                last_update_date = max(existing["last_update_date"] or event_date, event_date)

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
                        company = ?,
                        job_title = ?,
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
                        best_company,
                        best_title,
                        final_status,
                        applied_date,
                        last_update_date,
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
        
    def get_jobs_needing_pdf_link(self) -> List[JobRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                WHERE pdf_filename IS NULL
                   OR pdf_filename = ''
                   OR job_title = 'Unknown Role'
                ORDER BY applied_date DESC
                """
            ).fetchall()
            return [JobRecord(**dict(r)) for r in rows]

    def update_job_pdf_metadata(
        self,
        job_id: str,
        pdf_filename: str,
        job_title: Optional[str] = None,
        location: Optional[str] = None,
        company: Optional[str] = None,
    ) -> None:
        with self._connect() as conn:
            current = conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if not current:
                return

            final_company = company or current["company"]
            final_title = job_title or current["job_title"]

            # If resolving company reveals an existing row for the same company + role, merge them!
            if company and company != current["company"]:
                existing = self._find_matching_job(
                    conn,
                    thread_id=current["gmail_thread_id"] or "",
                    company=final_company,
                    title=final_title,
                )
                if existing and existing["job_id"] != job_id:
                    merged_emails = existing["email_count"] + current["email_count"]
                    earliest_applied = min(
                        d for d in (existing["applied_date"], current["applied_date"]) if d
                    )
                    latest_update = max(
                        d for d in (existing["last_update_date"], current["last_update_date"]) if d
                    )
                    conn.execute(
                        """
                        UPDATE jobs SET
                            email_count = ?,
                            applied_date = ?,
                            last_update_date = ?,
                            pdf_filename = COALESCE(NULLIF(pdf_filename, ''), ?),
                            location = COALESCE(NULLIF(location, ''), ?)
                        WHERE job_id = ?
                        """,
                        (
                            merged_emails,
                            earliest_applied,
                            latest_update,
                            pdf_filename,
                            location,
                            existing["job_id"],
                        ),
                    )
                    conn.execute(
                        "UPDATE processed_emails SET job_id = ? WHERE job_id = ?",
                        (existing["job_id"], job_id),
                    )
                    conn.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))
                    return

            conn.execute(
                """
                UPDATE jobs SET
                    company = COALESCE(NULLIF(?, ''), company),
                    pdf_filename = ?,
                    job_title = COALESCE(NULLIF(?, ''), job_title),
                    location = COALESCE(NULLIF(?, ''), location)
                WHERE job_id = ?
                """,
                (company, pdf_filename, job_title, location, job_id),
            )

    @staticmethod
    def _normalize_role(role: str) -> str:
        role = re.sub(
            r"\s*[\(\[](?:m/w/d|w/m/d|f/m/d|m\|w\|d|m_w_d|w_m_d|f_m_d|all genders)[\)\]]",
            "",
            role,
            flags=re.IGNORECASE,
        )
        return re.sub(r"[^a-z0-9]+", " ", role.lower()).strip()

    @classmethod
    def _roles_compatible(cls, r1: str, r2: str) -> bool:
        n1, n2 = cls._normalize_role(r1), cls._normalize_role(r2)
        if not n1 or not n2:
            return False
        if "unknown role" in (n1, n2):
            return True
        if n1 == n2:
            return True

        # Strip generic filler words so "Senior AI Solutions Engineer" != "AI Engineer"
        stopwords = {"m", "w", "d", "f", "all", "genders", "for", "the", "a", "an", "and", "of", "in", "at", "bei"}
        t1 = {w for w in n1.split() if w not in stopwords}
        t2 = {w for w in n2.split() if w not in stopwords}
        if not t1 or not t2:
            return False

        # Require near-identical core tokens (Jaccard >= 0.75) so distinct roles never merge
        jaccard = len(t1 & t2) / len(t1 | t2)
        return jaccard >= 0.75
    def update_job_status(self, job_id: str, new_status: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = ? WHERE job_id = ?",
                (new_status, job_id),
            )