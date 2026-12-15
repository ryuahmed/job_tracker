import base64
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Tuple

from src.config import Settings
from src.models import ApplicationStatus, EmailEvent


class EmailParser:
    def __init__(self, settings: Settings):
        self.stage_keywords = settings.stage_keywords
        self.ats_domains = settings.ats_domains
        noise_pattern = "|".join(re.escape(w) for w in settings.sender_noise_words)
        self._noise_regex = re.compile(rf"\b({noise_pattern})\b", flags=re.IGNORECASE)

    def parse(self, raw_msg: dict) -> EmailEvent:
        payload = raw_msg.get("payload", {})
        headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}

        subject = headers.get("subject", "(No Subject)").strip()
        sender = headers.get("from", "").strip()
        received_at = self._parse_date(headers.get("date", ""))
        body_text = self._extract_body(payload)

        combined = f"{subject}\n{body_text}".lower()
        stage = self._classify_stage(combined)
        company, role = self._extract_company_and_role(sender, subject, body_text)

        return EmailEvent(
            message_id=raw_msg["id"],
            thread_id=raw_msg["threadId"],
            sender=sender,
            subject=subject,
            received_at=received_at,
            detected_stage=stage,
            company_guess=company,
            role_guess=role,
        )

    @staticmethod
    def _parse_date(date_header: str) -> datetime:
        try:
            dt = parsedate_to_datetime(date_header)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return datetime.now(timezone.utc)

    def _extract_body(self, payload: dict) -> str:
        plain = self._find_mime_part(payload, "text/plain")
        if plain:
            return plain
        html = self._find_mime_part(payload, "text/html")
        if html:
            text = re.sub(r"<style[^>]*>.*?</style>", " ", html, flags=re.DOTALL | re.IGNORECASE)
            text = re.sub(r"<[^>]+>", " ", text)
            return re.sub(r"\s+", " ", unescape(text)).strip()
        return ""

    def _find_mime_part(self, payload: dict, target_mime: str) -> str:
        if payload.get("mimeType") == target_mime and payload.get("body", {}).get("data"):
            raw_bytes = base64.urlsafe_b64decode(payload["body"]["data"])
            return raw_bytes.decode("utf-8", errors="ignore")
        for part in payload.get("parts", []):
            found = self._find_mime_part(part, target_mime)
            if found:
                return found
        return ""

    def _classify_stage(self, lower_text: str) -> ApplicationStatus:
        for status, keywords in self.stage_keywords:
            if any(kw in lower_text for kw in keywords):
                return status
        return ApplicationStatus.APPLIED

    def _extract_company_and_role(
        self, sender: str, subject: str, body_text: str
    ) -> Tuple[str, str]:
        company = self._extract_company(sender, subject)
        role = self._extract_role(subject, body_text)
        return company, role

    def _extract_company(self, sender: str, subject: str) -> str:
        subj_match = re.search(
            r"(?:application (?:to|at|with)|bewerbung (?:bei|an))\s+([A-ZÄÖÜ][\w&.\- ]{1,35})",
            subject,
        )
        if subj_match:
            return subj_match.group(1).strip(" -|:,.")

        display_match = re.match(r'^"?([^"<]+)"?\s*<', sender)
        if display_match:
            cleaned = self._noise_regex.sub("", display_match.group(1)).strip(" -|@")
            if cleaned and cleaned.lower() not in self.ats_domains:
                return cleaned

        domain_match = re.search(r"@([a-zA-Z0-9-]+)\.", sender)
        if domain_match:
            domain = domain_match.group(1).lower()
            if domain not in self.ats_domains:
                return domain.capitalize()

        return "Unknown Company"

    @staticmethod
    def _extract_role(subject: str, body_text: str) -> str:
        patterns = [
            r"(?:application for|applying for|applied to|role[:\-]|position[:\-]|bewerbung als|stelle als)\s+([^|\-–—\(\)\n]{3,70})",
            r"(?:for the|for our|für die stelle|auf die position)\s+([A-ZÄÖÜ][^.\n]{3,65}?)\s+(?:position|role|opening|stelle|position)",
        ]
        for source in (subject, body_text[:800]):
            for pat in patterns:
                match = re.search(pat, source, flags=re.IGNORECASE)
                if match:
                    return match.group(1).strip(" -|:.")

        fallback = re.sub(r"^(re|fw|fwd|aw|wg):\s*", "", subject, flags=re.IGNORECASE).strip()
        return fallback[:65] if fallback else "Unknown Role"