from pathlib import Path
from typing import Dict, List

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.config import Settings
from src.models import JobRecord
from src.stage1_gmail.client import SCOPES
from src.storage.sqlite_store import SQLiteStore


class SheetExporter:
    SHEET_NAME = "Applications"
    HEADERS = [
        "Job ID",
        "Company",
        "Job Title",
        "Status",
        "Tier",
        "Applied Date",
        "Last Update",
        "Interview Date",
        "Decision Date",
        "Emails",
        "PDF File",
        "Location",
        "Latest Subject",
        "My Notes",  # Safe manual column for your own remarks in Google Sheets
    ]

    def __init__(self, settings: Settings, store: SQLiteStore):
        self.settings = settings
        self.store = store

    def export(self) -> str:
        jobs = self.store.get_all_jobs()
        if self.settings.export_mode == "google_sheets":
            return self._export_google_sheets(jobs)
        return self._export_local_xlsx(jobs)

    def _get_sheets_service(self):
        if not self.settings.gmail_token_path.exists():
            raise FileNotFoundError(
                "token.json not found. Run Stage 1 Gmail authentication first."
            )
        creds = Credentials.from_authorized_user_file(
            str(self.settings.gmail_token_path), SCOPES
        )
        return build("sheets", "v4", credentials=creds)

    def _export_google_sheets(self, jobs: List[JobRecord]) -> str:
        if not self.settings.google_sheet_id:
            raise ValueError("GOOGLE_SHEET_ID is missing in .env")

        service = self._get_sheets_service()
        sheet_id = self.settings.google_sheet_id
        range_name = f"{self.SHEET_NAME}!A1:N"

        # 1. Read existing sheet rows so manual edits (like "My Notes") are preserved
        existing_res = (
            service.spreadsheets()
            .values()
            .get(spreadsheetId=sheet_id, range=range_name)
            .execute()
        )
        existing_rows = existing_res.get("values", [])

        existing_by_id: Dict[str, List[str]] = {}
        if len(existing_rows) > 1:
            for row in existing_rows[1:]:
                if row and row[0]:
                    # Pad short rows to 14 columns
                    padded = row + [""] * (len(self.HEADERS) - len(row))
                    existing_by_id[row[0]] = padded

        # 2. Merge SQLite state with any existing Google Sheet manual fields
        merged_rows: List[List] = [self.HEADERS]
        seen_ids = set()

        for job in jobs:
            seen_ids.add(job.job_id)
            prev = existing_by_id.get(job.job_id)
            manual_notes = prev[13] if prev else ""
            # Keep user-edited Company/Title/Location if they fixed a typo in Sheets
            company = prev[1] if (prev and prev[1] and prev[1] != "Unknown Company") else job.company
            title = prev[2] if (prev and prev[2] and prev[2] != "Unknown Role") else job.job_title
            location = prev[11] if (prev and prev[11]) else (job.location or "")

            merged_rows.append(
                            [
                                job.job_id,
                                company,
                                title,
                                job.status.value if hasattr(job.status, "value") else str(job.status),
                                job.tier,
                                str(job.applied_date) if job.applied_date else "",
                                str(job.last_update_date) if job.last_update_date else "",
                                str(job.interview_date) if job.interview_date else "",
                                str(job.decision_date) if job.decision_date else "",
                                job.email_count,
                                job.pdf_filename or "",
                                location,
                                job.notes or "",
                                manual_notes,
                            ]
                        )

        # Keep any manually added rows in Google Sheets that aren't in SQLite
        for jid, prev_row in existing_by_id.items():
            if jid not in seen_ids:
                merged_rows.append(prev_row)

        # 3. Clear & write updated rows cleanly
        service.spreadsheets().values().clear(
            spreadsheetId=sheet_id, range=range_name
        ).execute()

        service.spreadsheets().values().update(
            spreadsheetId=sheet_id,
            range=f"{self.SHEET_NAME}!A1",
            valueInputOption="USER_ENTERED",
            body={"values": merged_rows},
        ).execute()

        return f"https://docs.google.com/spreadsheets/d/{sheet_id}"

    def _export_local_xlsx(self, jobs: List[JobRecord]) -> str:
        wb = Workbook()
        ws = wb.active
        ws.title = self.SHEET_NAME

        header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)

        ws.append(self.HEADERS)
        for col_idx in range(1, len(self.HEADERS) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="left", vertical="center")

        ws.freeze_panes = "A2"

        for job in jobs:
            ws.append(
                [
                    job.job_id,
                    job.company,
                    job.job_title,
                    job.status.value if hasattr(job.status, "value") else str(job.status),
                    job.tier,
                    job.applied_date or "",
                    job.last_update_date or "",
                    job.interview_date or "",
                    job.decision_date or "",
                    job.email_count,
                    job.pdf_filename or "",
                    job.location or "",
                    job.notes or "",
                    "",
                ]
            )

        for col_idx, col_cells in enumerate(ws.columns, start=1):
            max_len = max(len(str(cell.value or "")) for cell in col_cells)
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 12), 50)

        out_path: Path = self.settings.local_export_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(out_path)
        return str(out_path)