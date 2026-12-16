import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Set, Tuple

from src.config import Settings
from src.storage.sqlite_store import SQLiteStore

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None


class PdfLinker:
    IGNORE_PDF_WORDS = (
        "arbeitszeugnis",
        "zeugnis",
        "kowshik",
        "ahmed",
        "lebenslauf",
        "anschreiben",
        "cover letter",
        "resume",
        "cv",
    )

    GERMAN_CITIES = (
        "Bochum",
        "Dortmund",
        "Düsseldorf",
        "Essen",
        "Köln",
        "Cologne",
        "Berlin",
        "München",
        "Munich",
        "Hamburg",
        "Frankfurt",
        "Stuttgart",
        "Starnberg",
        "Wiesbaden",
        "Hürth",
        "Aachen",
        "Bielefeld",
        "Alzenau",
        "Remote",
        "Hybrid",
    )

    def __init__(self, settings: Settings, store: SQLiteStore):
        self.pdf_dir: Path = Path(settings.job_pdf_dir)
        self.store = store

    def sync(self) -> int:
        return self.run()

    def run(self) -> int:
        if not self.pdf_dir.exists():
            print(f"[Stage 2] PDF directory not found: {self.pdf_dir}")
            return 0

        candidates = self.store.get_jobs_needing_pdf_link()
        if not candidates:
            return 0

        pdf_files = [
            p
            for p in sorted(
                self.pdf_dir.glob("*.pdf"),
                key=lambda f: f.stat().st_mtime,
                reverse=True,
            )
            if not any(
                bad in re.sub(r"[_\-\s]+", " ", p.stem.lower())
                for bad in self.IGNORE_PDF_WORDS
            )
        ]
        if not pdf_files:
            return 0

        parsed_pdfs = []
        for pdf_path in pdf_files:
            fn_role, fn_company, fn_loc = self._parse_filename(pdf_path.stem)
            pdf_text = self._read_pdf_text(pdf_path)
            pdf_mtime = datetime.fromtimestamp(pdf_path.stat().st_mtime, tz=timezone.utc).date()
            parsed_pdfs.append((pdf_path, fn_role, fn_company, fn_loc, pdf_text, pdf_mtime))

        used_pdfs: Set[str] = set()
        linked_count = 0

        for job in candidates:
            job_comp_norm = self._norm(job.company)
            job_role_norm = self._norm_role(job.job_title)
            is_unknown_company = not job_comp_norm or job_comp_norm == "unknown company"

            for pdf_path, fn_role, fn_company, fn_loc, pdf_text, pdf_mtime in parsed_pdfs:
                if pdf_path.name in used_pdfs:
                    continue

                fn_comp_norm = self._norm(fn_company or "")
                fn_role_norm = self._norm_role(fn_role or "")
                haystack_norm = self._norm(f"{pdf_path.stem} {pdf_text[:2500]}")

                matched = False
                if not is_unknown_company:
                    # Standard match: Company matches PDF filename or body
                    matched = bool(
                        (fn_comp_norm and (job_comp_norm in fn_comp_norm or fn_comp_norm in job_comp_norm))
                        or (job_comp_norm in haystack_norm)
                    )
                else:
                    # StepStone / LinkedIn receipt with Unknown Company:
                    # Require strict role match + PDF saved within +-1 day of email
                    if (
                        job_role_norm
                        and job_role_norm != "unknown role"
                        and fn_role_norm
                        and self._strict_role_match(job_role_norm, fn_role_norm)
                        and self._dates_close(job.applied_date, pdf_mtime, max_days=1)
                    ):
                        matched = True

                if not matched:
                    continue

                extracted_title = fn_role or self._extract_title_from_text(pdf_text, job.company)
                extracted_loc = fn_loc or self._extract_location(pdf_text)
                extracted_company = (
                    self._clean_extracted_company(fn_company)
                    if is_unknown_company and fn_company
                    else None
                )

                new_title = (
                    extracted_title
                    if job.job_title == "Unknown Role" and extracted_title
                    else None
                )
                new_loc = extracted_loc if not job.location else None

                self.store.update_job_pdf_metadata(
                    job_id=job.job_id,
                    pdf_filename=pdf_path.name,
                    job_title=new_title,
                    location=new_loc,
                    company=extracted_company,
                )
                used_pdfs.add(pdf_path.name)
                linked_count += 1
                break

        return linked_count

    @staticmethod
    def _clean_extracted_company(raw_company: str) -> str:
        cleaned = re.sub(
            r"\b(gmbh|ag|se|kg|ohg|ug|mbh|inc|ltd|llc|holding|group)\b",
            "",
            raw_company,
            flags=re.IGNORECASE,
        )
        return re.sub(r"\s+", " ", cleaned).strip(" -|,.")

    @staticmethod
    def _norm(text: str) -> str:
        text = re.sub(r"\b(gmbh|ag|se|kg|mbh|group|holding)\b", "", text, flags=re.IGNORECASE)
        return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()

    @staticmethod
    def _norm_role(role: str) -> str:
        role = re.sub(
            r"\s*[\(\[](?:m/w/d|w/m/d|f/m/d|m\|w\|d|m_w_d|w_m_d|f_m_d|all genders)[\)\]]",
            "",
            role,
            flags=re.IGNORECASE,
        )
        return re.sub(r"[^a-z0-9]+", " ", role.lower()).strip()

    @staticmethod
    def _roles_match(r1: str, r2: str) -> bool:
        if r1 == r2 or r1 in r2 or r2 in r1:
            return True
        t1, t2 = set(r1.split()), set(r2.split())
        return len(t1 & t2) >= 2 and len(t1 & t2) / max(len(t1), len(t2)) >= 0.6

    @staticmethod
    def _dates_close(d1, d2, max_days: int = 5) -> bool:
        if not d1 or not d2:
            return True
        return abs((d1 - d2).days) <= max_days

    def _parse_filename(self, stem: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        m = re.match(
            r"^(?P<role>.+?)\s*-\s*Job at\s+(?P<company>.+?)(?:\s+in\s+(?P<loc>.+))?$",
            stem,
            flags=re.IGNORECASE,
        )
        if m:
            role = re.sub(r"\s*\([mwfd_\|/]+\)", "", m.group("role"), flags=re.IGNORECASE).strip()
            company = m.group("company").strip()
            loc = m.group("loc").strip() if m.group("loc") else None
            return role, company, loc

        m2 = re.match(r"^(?P<company>[^\-]+?)\s*-\s*(?P<role>.+)$", stem)
        if m2:
            company = m2.group("company").strip()
            role = re.sub(r"\s*\([mwfd_\|/]+\)", "", m2.group("role"), flags=re.IGNORECASE).strip()
            return role, company, None

        return None, None, None

    @staticmethod
    def _read_pdf_text(pdf_path: Path) -> str:
        if PdfReader is None:
            return ""
        try:
            reader = PdfReader(str(pdf_path))
            return "\n".join((page.extract_text() or "") for page in reader.pages[:2])
        except Exception:
            return ""

    @staticmethod
    def _extract_title_from_text(pdf_text: str, company: str) -> Optional[str]:
        for line in [ln.strip() for ln in pdf_text.splitlines() if ln.strip()][:10]:
            if len(line) <= 80 and company.lower() != line.lower():
                if re.search(
                    r"\b(engineer|developer|entwickler|scientist|analyst|researcher|intern|werkstudent)\b",
                    line,
                    flags=re.IGNORECASE,
                ):
                    return line
        return None

    def _extract_location(self, pdf_text: str) -> Optional[str]:
        for city in self.GERMAN_CITIES:
            if re.search(rf"\b{re.escape(city)}\b", pdf_text[:2500], flags=re.IGNORECASE):
                return city
        return None
    @staticmethod
    def _strict_role_match(r1: str, r2: str) -> bool:
        if r1 == r2:
            return True
        stopwords = {"m", "w", "d", "f", "all", "genders", "for", "the", "a", "an", "and", "of", "in", "at", "bei"}
        t1 = {w for w in r1.split() if w not in stopwords}
        t2 = {w for w in r2.split() if w not in stopwords}
        if not t1 or not t2:
            return False
        return (len(t1 & t2) / len(t1 | t2)) >= 0.75