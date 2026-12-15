import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

from config.ats_domains import ATS_DOMAINS, SENDER_NOISE_WORDS
from config.email_keywords import GMAIL_SEARCH_TERMS, STAGE_KEYWORDS
from src.models import ApplicationStatus

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _resolve_path(env_key: str, default: str) -> Path:
    raw = os.getenv(env_key, default)
    path = Path(raw)
    return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


@dataclass(frozen=True)
class Settings:
    # Stage 1: Gmail
    gmail_credentials_path: Path = _resolve_path("GMAIL_CREDENTIALS_PATH", "credentials.json")
    gmail_token_path: Path = _resolve_path("GMAIL_TOKEN_PATH", "token.json")
    initial_lookback_days: int = int(os.getenv("INITIAL_LOOKBACK_DAYS", "30"))
    gmail_search_terms: list[str] = field(default_factory=lambda: GMAIL_SEARCH_TERMS)
    stage_keywords: list[tuple[ApplicationStatus, list[str]]] = field(
        default_factory=lambda: STAGE_KEYWORDS
    )
    ats_domains: set[str] = field(default_factory=lambda: ATS_DOMAINS)
    sender_noise_words: list[str] = field(default_factory=lambda: SENDER_NOISE_WORDS)

    # Stage 2: Job Description PDFs
    job_pdf_dir: Path = _resolve_path("JOB_PDF_DIR", "data/job_pdfs")

    # Stage 3: Gemini Tiering (Expandable)
    enable_gemini_tiering: bool = os.getenv("ENABLE_GEMINI_TIERING", "false").lower() == "true"
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

    # Stage 4: Export & Local Storage
    db_path: Path = _resolve_path("DB_PATH", "data/db/tracker.db")
    export_mode: str = os.getenv("EXPORT_MODE", "local")
    local_export_path: Path = _resolve_path("LOCAL_EXPORT_PATH", "data/exports/applications.xlsx")
    google_sheet_id: str = os.getenv("GOOGLE_SHEET_ID", "")

    def ensure_dirs(self) -> None:
        self.job_pdf_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.local_export_path.parent.mkdir(parents=True, exist_ok=True)