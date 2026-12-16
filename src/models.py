from datetime import date, datetime
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class ApplicationStatus(str, Enum):
    SAVED = "Saved (PDF Only)"
    APPLIED = "Applied"
    ASSESSMENT = "Assessment"
    INTERVIEW = "Interview"
    OFFER = "Offer"
    REJECTED = "Rejected"
    GHOSTED = "Ghosted"
    ONLINE = "Online"



class EmailEvent(BaseModel):
    message_id: str
    thread_id: str
    sender: str
    subject: str
    received_at: datetime
    detected_stage: ApplicationStatus
    company_guess: Optional[str] = None
    role_guess: Optional[str] = None


class JobRecord(BaseModel):
    job_id: str                          # Deterministic key (e.g., hash of normalized company + role)
    company: str
    job_title: str
    status: ApplicationStatus = ApplicationStatus.APPLIED
    tier: str = "Unranked"               # Populated in Stage 3 when Gemini tiering is enabled
    applied_date: Optional[date] = None
    last_update_date: Optional[date] = None
    interview_date: Optional[date] = None
    decision_date: Optional[date] = None
    email_count: int = 0
    pdf_filename: Optional[str] = None
    location: Optional[str] = None
    gmail_thread_id: Optional[str] = None
    notes: str = ""