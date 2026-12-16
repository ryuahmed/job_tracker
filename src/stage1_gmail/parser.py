import base64
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Optional, Tuple

from src.config import Settings
from src.models import ApplicationStatus, EmailEvent


class EmailParser:
    SELF_NAMES = {
        "kowshik",
        "ahmed",
        "kowshik ahmed",
        "ryu",
        "ryu ahmed",
        "ryuahmed",
        "gmail",
        "googlemail",
    }

    GENERIC_COMPANIES = {
        "email",
        "portal",
        "onlinebewerbungsserver",
        "bewerbungsmanager",
        "jobagent",
        "linkedin",
        "stepstone",
        "indeed",
        "xing",
        "noreply",
        "no-reply",
        "recruiting",
        "karriere",
        "jobs",
        "hr",
        "games direct",
    }

    LEGAL_SUFFIXES = re.compile(
        r"\b(gmbh|ag|se|kg|ohg|ug|mbh|inc|ltd|llc|corp|corporation|co\.?|holding|group|deutschland|germany)\b",
        flags=re.IGNORECASE,
    )

    NOISE_SENDERS = (
        "payments-noreply@google.com",
        "googlepay-noreply@google.com",
        "drive-shares-dm-noreply@google.com",
        "drive-shares-noreply@google.com",
        "cinestar.de",
        "researchgate.net",
        "jobalerts-noreply@linkedin.com",
        "groups-noreply@linkedin.com",
        "invitations@linkedin.com",
        "messages-noreply@linkedin.com",
        "paypal.",
        "amazon.",
        "lieferando.",
        "uber.",
        "db.de",
        "bahn.de",
    )

    NOISE_PHRASES = (
        "google pay",
        "zahlungsbestätigung",
        "rechnung",
        "receipt",
        "invoice",
        "kinoticket",
        "mietvertrag",
        "wohnung",
        "nachmieter",
        "kaution",
        "nebenkosten",
        "spreadsheet shared with you",
        "don't forget about your saved job",
        "found new jobs you may be interested in",
        "accepted your invitation",
        "don’t miss conversations in",
        "don't miss conversations in",
        "keep your options open with",
        "einladung zur kununu bewertung",
        "games direct",
        "great games need great stories",
    )

    JOB_INTENT_KEYWORDS = (
        "your application",
        "thank you for applying",
        "thank you for your application",
        "application received",
        "has been sent",
        "applied for",
        "candidate",
        "candidacy",
        "talent acquisition",
        "hiring team",
        "hiring manager",
        "deine bewerbung",
        "ihre bewerbung",
        "vielen dank für deine bewerbung",
        "vielen dank für ihre bewerbung",
        "eingangsbestätigung",
        "vorstellungsgespräch",
        "kennenlerngespräch",
        "absage",
        "bewerbungsprozess",
        "online-bewerbung",
    )

    NON_ROLE_PHRASES = re.compile(
        r"^(re|fw|fwd|aw|wg)?[:\s]*("
        r"thank you|thanks|vielen dank|update|your application|ihre bewerbung|deine bewerbung|"
        r"eingangsbestätigung|rückmeldung|status|notification|application received|"
        r"access to applicant management|willkommen|bewerbungsmanager|unknown role"
        r")\b",
        flags=re.IGNORECASE,
    )

    def __init__(self, settings: Settings):
        self.stage_keywords = settings.stage_keywords
        self.ats_domains = {d.lower() for d in settings.ats_domains}
        noise_pattern = "|".join(re.escape(w) for w in settings.sender_noise_words)
        self._noise_regex = re.compile(rf"\b({noise_pattern})\b", flags=re.IGNORECASE)

    def parse(self, raw_msg: dict) -> Optional[EmailEvent]:
        payload = raw_msg.get("payload", {})
        headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}

        subject = headers.get("subject", "(No Subject)").strip()
        sender = headers.get("from", "").strip()
        received_at = self._parse_date(headers.get("date", ""))
        body_text = self._extract_body(payload)

        # Ignore outgoing emails sent from your own address
        if any(me in sender.lower() for me in self.SELF_NAMES):
            return None

        if not self._is_job_email(sender, subject, body_text):
            return None

        sender_low = sender.lower()
        body_low = body_text.lower()

        # 1. StepStone automated confirmations -> separate Online rows
        if "stepstone" in sender_low or "my stepstone" in body_low:
            role = self._extract_role(subject, body_text, "")
            return EmailEvent(
                message_id=raw_msg["id"],
                thread_id=raw_msg["threadId"],
                sender=sender,
                subject=subject,
                received_at=received_at,
                detected_stage=ApplicationStatus.ONLINE,
                company_guess="StepStone",
                role_guess=role,
            )

        # 2. LinkedIn Easy Apply confirmations ("Kowshik, your application for ... has been sent")
        if "jobs-noreply@linkedin.com" in sender_low or (
            "linkedin" in sender_low and "has been sent" in subject.lower()
        ):
            role = self._extract_role(subject, body_text, "")
            return EmailEvent(
                message_id=raw_msg["id"],
                thread_id=raw_msg["threadId"],
                sender=sender,
                subject=subject,
                received_at=received_at,
                detected_stage=ApplicationStatus.ONLINE,
                company_guess="LinkedIn",
                role_guess=role,
            )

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

    def _is_job_email(self, sender: str, subject: str, body_text: str) -> bool:
        sender_lower = sender.lower()
        if any(bad in sender_lower for bad in self.NOISE_SENDERS):
            return False

        text_lower = f"{subject}\n{body_text[:2500]}".lower()
        if any(phrase in text_lower for phrase in self.NOISE_PHRASES):
            return False

        is_ats = any(ats in sender_lower for ats in self.ats_domains)
        if is_ats:
            return True

        return any(kw in text_lower for kw in self.JOB_INTENT_KEYWORDS)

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
        company = self._extract_company(sender, subject, body_text)
        role = self._extract_role(subject, body_text, company)
        return company, role

    def _clean_company_name(self, raw: str) -> str:
        cleaned = re.split(r"\s*(?:[–—\-/|\(\[]|\bbei\b|\bin\b)\s*", raw, maxsplit=1)[0]
        cleaned = re.sub(
            r"\bvia\s+(linkedin|workday|stepstone|indeed|xing|smartrecruiters|greenhouse|lever|personio)\b",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = self._noise_regex.sub("", cleaned)
        cleaned = self.LEGAL_SUFFIXES.sub("", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" -|@:&,.()\"'")

        low = cleaned.lower()
        if (
            not cleaned
            or len(cleaned) < 2
            or low in self.SELF_NAMES
            or low in self.GENERIC_COMPANIES
            or low in self.ats_domains
        ):
            return ""
        return cleaned

    def _extract_company(self, sender: str, subject: str, body_text: str) -> str:
        # 1. LinkedIn confirmation body ("Your application was sent to <Company>" OR "<Role> at <Company>")
        li_patterns = [
            r"your application was sent to\s+([A-ZÄÖÜ0-9][\w&.\- ]{1,40})",
            r"application for .+?\s+(?:at|bei)\s+([A-ZÄÖÜ0-9][\w&.\- ]{1,40})",
        ]
        for pat in li_patterns:
            li_match = re.search(pat, f"{subject}\n{body_text[:1500]}", flags=re.IGNORECASE)
            if li_match:
                candidate = self._clean_company_name(li_match.group(1))
                if candidate:
                    return candidate

        # 2. Subject patterns ("Application to Bosch", "Bewerbung bei der Constantin Entertainment GmbH")
        subj_patterns = [
            r"(?:application (?:to|at|with)|applying (?:to|at|with)|update from)\s+(?:the\s+)?([A-ZÄÖÜ0-9][\w&.\- ]{1,40})",
            r"(?:bewerbung|eingangsbestätigung|rückmeldung)\s+(?:bei|an|von)\s+(?:der\s+|die\s+|dem\s+)?([A-ZÄÖÜ0-9][\w&.\- ]{1,40})",
            r"\bbei\s+(?:der\s+|die\s+)?([A-ZÄÖÜ0-9][\w&.\- ]{1,35})\s+(?:in\s+[A-ZÄÖÜ]|eingegangen|angekommen)",
        ]
        for pat in subj_patterns:
            m = re.search(pat, subject, flags=re.IGNORECASE)
            if m:
                candidate = self._clean_company_name(m.group(1))
                if candidate:
                    return candidate

        # 3. Sender display name ("Eickhoff Recruiting <jobs@eickhoff.de>")
        display_match = re.match(r'^"?([^"<]+)"?\s*<', sender)
        if display_match:
            candidate = self._clean_company_name(display_match.group(1))
            if candidate:
                return candidate

        # 4. ATS subdomain ("acme.myworkday.com" or "acme-jobs.personio.de")
        sub_match = re.search(
            r"@([a-zA-Z0-9-]+)(?:-jobs|-careers)?\.(?:myworkday|personio|greenhouse|lever|smartrecruiters|recruitee)\.",
            sender,
            flags=re.IGNORECASE,
        )
        if sub_match:
            candidate = self._clean_company_name(sub_match.group(1).replace("-", " ").title())
            if candidate:
                return candidate

        # 5. Corporate sender domain ("hr@sonarsource.com" -> "Sonarsource")
        domain_match = re.search(r"@([a-zA-Z0-9-]+)\.", sender)
        if domain_match:
            domain = domain_match.group(1).lower()
            if (
                domain not in self.ats_domains
                and domain not in self.SELF_NAMES
                and domain not in self.GENERIC_COMPANIES
            ):
                return domain.capitalize()

        # 6. Body signature ("Ihr <Company> Recruiting-Team" / "Your <Company> Recruiting Team")
        body_match = re.search(
            r"(?:ihr|your)\s+([A-ZÄÖÜ][\w&.\- ]{2,35}?)\s+(?:recruiting|talent|hr|karriere)[\s\-]*team",
            body_text[:1800],
            flags=re.IGNORECASE,
        )
        if body_match:
            candidate = self._clean_company_name(body_match.group(1))
            if candidate:
                return candidate

        return "Unknown Company"

    def _clean_role_name(self, raw: str, company: str) -> str:
        role = raw.strip(" \"'-|:.")
        role = re.sub(r"\s+(?:has|was)\s+been\s+sent.*$", "", role, flags=re.IGNORECASE).strip()
        role = re.sub(r'["\']?\s*(?:ist abgeschlossen|is complete|wurde übermittelt).*$', "", role, flags=re.IGNORECASE).strip()
        role = re.sub(r"\s+(?:bei|at|with|in|role\b).*$", "", role, flags=re.IGNORECASE).strip()
        role = re.sub(
            r"\s*[\(\[](?:m/w/d|w/m/d|f/m/d|m\|w\|d|m\b|all genders)[\)\]]?",
            "",
            role,
            flags=re.IGNORECASE,
        ).strip()
        role = re.sub(r"^(?:the|die|der|das)\s+", "", role, flags=re.IGNORECASE).strip()
        role = role.strip(" \"'-|:.")
        if company and role.lower() == company.lower():
            return ""
        if self.NON_ROLE_PHRASES.match(role) or len(role) < 3:
            return ""
        return role[:75]

    def _extract_role(self, subject: str, body_text: str, company: str) -> str:
        patterns = [
            r"(?:application for|applying for|applied to|role[:\-]|position[:\-]|bewerbung als|stelle als)\s+([^\n\|\-–—]{3,75})",
            r"(?:for the|for our|für die stelle|auf die position)\s+([A-ZÄÖÜ][^\n\.]{3,65}?)\s+(?:position|role|opening|stelle)",
            r"^([A-ZÄÖÜ][^\n\|\-–—]{3,65}(?:engineer|developer|entwickler|scientist|analyst|intern|werkstudent|manager|specialist|consultant)[^\n\|\-–—]{0,25})\s*(?:bei|at|\-|–|—|\|)",
        ]
        for source in (subject, body_text[:1500]):
            for pat in patterns:
                match = re.search(pat, source, flags=re.IGNORECASE | re.MULTILINE)
                if match:
                    cleaned = self._clean_role_name(match.group(1), company)
                    if cleaned:
                        return cleaned

        cleaned_subj = re.sub(r"^(re|fw|fwd|aw|wg):\s*", "", subject, flags=re.IGNORECASE).strip()
        if re.search(
            r"\b(engineer|developer|entwickler|scientist|analyst|researcher|intern|werkstudent|architect|consultant|specialist)\b",
            cleaned_subj,
            flags=re.IGNORECASE,
        ):
            cleaned = self._clean_role_name(cleaned_subj, company)
            if cleaned:
                return cleaned

        return "Unknown Role"