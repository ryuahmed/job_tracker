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
        "Location",
        "Latest Email Subject",
        "My Notes",
        "PDF File",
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

        # 1. Read existing sheet rows so manual edits (Status, Tier, Location, My Notes) are preserved
        existing_res = (
            service.spreadsheets()
            .values()
            .get(spreadsheetId=sheet_id, range=range_name)
            .execute()
        )
        existing_rows = existing_res.get("values", [])

        existing_by_id: Dict[str, List[str]] = {}
        existing_by_company: Dict[str, List[str]] = {}
        manual_only_rows: List[List[str]] = []

        if len(existing_rows) > 1:
            for row in existing_rows[1:]:
                if not row or not row[0]:
                    continue
                padded = row + [""] * (len(self.HEADERS) - len(row))
                jid = padded[0].strip()
                comp_key = padded[1].strip().lower()

                if jid.startswith("manual_"):
                    manual_only_rows.append(padded)
                    continue

                existing_by_id[jid] = padded
                if comp_key and comp_key != "unknown company":
                    prev_comp_row = existing_by_company.get(comp_key)
                    if prev_comp_row is None or (padded[12] and not prev_comp_row[12]):
                        existing_by_company[comp_key] = padded

        # 2. Merge SQLite state with preserved Google Sheet manual fields
        merged_rows: List[List] = [self.HEADERS]
        valid_statuses = {"Applied", "Online", "Interview", "Offer", "Rejected"}

        for job in jobs:
            prev = existing_by_id.get(job.job_id) or existing_by_company.get(
                job.company.strip().lower()
            )
            db_status = job.status.value if hasattr(job.status, "value") else str(job.status)
            sheet_status = prev[3].strip() if (prev and len(prev) > 3) else ""

            # If you manually changed Status in Sheets (anything other than Applied), keep it and sync to SQLite
            if sheet_status in valid_statuses and sheet_status != "Applied" and sheet_status != db_status:
                final_status = sheet_status
                self.store.update_job_status(job.job_id, sheet_status)
            else:
                final_status = db_status

            manual_notes = prev[12] if prev else ""
            tier = (
                prev[4]
                if (prev and prev[4] and prev[4] != "Unranked")
                else job.tier
            )
            company = (
                prev[1]
                if (prev and prev[1] and prev[1] != "Unknown Company")
                else job.company
            )
            title = (
                prev[2]
                if (prev and prev[2] and prev[2] != "Unknown Role")
                else job.job_title
            )
            location = prev[10] if (prev and prev[10]) else (job.location or "")

            merged_rows.append(
                [
                    job.job_id,
                    company,
                    title,
                    final_status,
                    tier,
                    str(job.applied_date) if job.applied_date else "",
                    str(job.last_update_date) if job.last_update_date else "",
                    str(job.interview_date) if job.interview_date else "",
                    str(job.decision_date) if job.decision_date else "",
                    job.email_count,
                    location,
                    job.notes or "",
                    manual_notes,
                    job.pdf_filename or "",
                ]
            )

        merged_rows.extend(manual_only_rows)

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

        self._format_google_sheet(service, sheet_id, len(merged_rows))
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
            cell.alignment = Alignment(horizontal="center", vertical="center")

        ws.freeze_panes = "D2"

        for job in jobs:
            ws.append(
                [
                    job.job_id,
                    job.company,
                    job.job_title,
                    job.status.value if hasattr(job.status, "value") else str(job.status),
                    job.tier,
                    str(job.applied_date) if job.applied_date else "",
                    str(job.last_update_date) if job.last_update_date else "",
                    str(job.interview_date) if job.interview_date else "",
                    str(job.decision_date) if job.decision_date else "",
                    job.email_count,
                    job.location or "",
                    job.notes or "",
                    "",
                    job.pdf_filename or "",
                ]
            )

        for col_idx, col_cells in enumerate(ws.columns, start=1):
            max_len = max(len(str(cell.value or "")) for cell in col_cells)
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 12), 45)

        out_path: Path = self.settings.local_export_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(out_path)
        return str(out_path)

    def _format_google_sheet(self, service, spreadsheet_id: str, total_rows: int) -> None:
        meta = service.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
        tab_id = 0
        for sheet in meta.get("sheets", []):
            props = sheet.get("properties", {})
            if props.get("title") == self.SHEET_NAME:
                tab_id = props.get("sheetId", 0)
                break

        end_row = max(total_rows, 500)

        def status_rule(status_text: str, bg_rgb: dict, fg_rgb: dict) -> dict:
            return {
                "addConditionalFormatRule": {
                    "rule": {
                        "ranges": [
                            {
                                "sheetId": tab_id,
                                "startRowIndex": 1,
                                "endRowIndex": end_row,
                                "startColumnIndex": 3,
                                "endColumnIndex": 4,
                            }
                        ],
                        "booleanRule": {
                            "condition": {
                                "type": "TEXT_EQ",
                                "values": [{"userEnteredValue": status_text}],
                            },
                            "format": {
                                "backgroundColor": bg_rgb,
                                "textFormat": {
                                    "foregroundColor": fg_rgb,
                                    "bold": True,
                                },
                            },
                        },
                    },
                    "index": 0,
                }
            }

        col_widths = [
            95,   # A: Job ID
            175,  # B: Company
            245,  # C: Job Title
            115,  # D: Status
            100,  # E: Tier
            115,  # F: Applied Date
            115,  # G: Last Update
            115,  # H: Interview Date
            115,  # I: Decision Date
            70,   # J: Emails
            140,  # K: Location
            260,  # L: Latest Email Subject
            220,  # M: My Notes
            180,  # N: PDF File
        ]

        requests = [
            # 1. Freeze Row 1 (Header) and Columns A:C (ID, Company, Title)
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": tab_id,
                        "gridProperties": {
                            "frozenRowCount": 1,
                            "frozenColumnCount": 3,
                        },
                    },
                    "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount",
                }
            },
            # 2. Header Row styling (Row 1)
            {
                "repeatCell": {
                    "range": {
                        "sheetId": tab_id,
                        "startRowIndex": 0,
                        "endRowIndex": 1,
                        "startColumnIndex": 0,
                        "endColumnIndex": len(self.HEADERS),
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {"red": 0.13, "green": 0.16, "blue": 0.22},
                            "textFormat": {
                                "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                                "bold": True,
                                "fontSize": 10,
                            },
                            "horizontalAlignment": "CENTER",
                            "verticalAlignment": "MIDDLE",
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",
                }
            },
            # 3. Data rows base styling: vertical middle + CLIP overflow
            {
                "repeatCell": {
                    "range": {
                        "sheetId": tab_id,
                        "startRowIndex": 1,
                        "endRowIndex": end_row,
                        "startColumnIndex": 0,
                        "endColumnIndex": len(self.HEADERS),
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "verticalAlignment": "MIDDLE",
                            "wrapStrategy": "CLIP",
                            "textFormat": {"fontSize": 10},
                        }
                    },
                    "fields": "userEnteredFormat(verticalAlignment,wrapStrategy,textFormat.fontSize)",
                }
            },
            # 4. Bold Company column (B)
            {
                "repeatCell": {
                    "range": {
                        "sheetId": tab_id,
                        "startRowIndex": 1,
                        "endRowIndex": end_row,
                        "startColumnIndex": 1,
                        "endColumnIndex": 2,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "textFormat": {"bold": True},
                        }
                    },
                    "fields": "userEnteredFormat.textFormat.bold",
                }
            },
            # 5. Center align Status, Tier, Dates, and Emails (Columns D..J)
            {
                "repeatCell": {
                    "range": {
                        "sheetId": tab_id,
                        "startRowIndex": 1,
                        "endRowIndex": end_row,
                        "startColumnIndex": 3,
                        "endColumnIndex": 10,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "horizontalAlignment": "CENTER",
                        }
                    },
                    "fields": "userEnteredFormat.horizontalAlignment",
                }
            },
            # 6. Format Date columns (F..I) as yyyy-mm-dd
            {
                "repeatCell": {
                    "range": {
                        "sheetId": tab_id,
                        "startRowIndex": 1,
                        "endRowIndex": end_row,
                        "startColumnIndex": 5,
                        "endColumnIndex": 9,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {
                                "type": "DATE",
                                "pattern": "yyyy-mm-dd",
                            }
                        }
                    },
                    "fields": "userEnteredFormat.numberFormat",
                }
            },
            # 7. Wrap text only in My Notes (Column M)
            # 7. Keep My Notes clipped so all rows stay uniform height (hover/click cell to read full note)
            {
                "repeatCell": {
                    "range": {
                        "sheetId": tab_id,
                        "startRowIndex": 1,
                        "endRowIndex": end_row,
                        "startColumnIndex": 12,
                        "endColumnIndex": 13,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "wrapStrategy": "CLIP",
                        }
                    },
                    "fields": "userEnteredFormat.wrapStrategy",
                }
            },
            # 8. Lock uniform row heights (Header = 34px, Data rows = 28px)
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": tab_id,
                        "dimension": "ROWS",
                        "startIndex": 0,
                        "endIndex": 1,
                    },
                    "properties": {"pixelSize": 34},
                    "fields": "pixelSize",
                }
            },
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": tab_id,
                        "dimension": "ROWS",
                        "startIndex": 1,
                        "endIndex": end_row,
                    },
                    "properties": {"pixelSize": 28},
                    "fields": "pixelSize",
                }
            },
            # 8. Conditional colors for Status (Column D)
            status_rule(
                "Rejected",
                {"red": 0.98, "green": 0.85, "blue": 0.85},
                {"red": 0.65, "green": 0.11, "blue": 0.11},
            ),
            status_rule(
                "Applied",
                {"red": 0.85, "green": 0.92, "blue": 0.99},
                {"red": 0.10, "green": 0.33, "blue": 0.65},
            ),
            status_rule(
                "Interview",
                {"red": 1.0, "green": 0.95, "blue": 0.80},
                {"red": 0.62, "green": 0.42, "blue": 0.02},
            ),
            status_rule(
                "Offer",
                {"red": 0.83, "green": 0.95, "blue": 0.86},
                {"red": 0.09, "green": 0.45, "blue": 0.19},
            ),
status_rule(
                "Online",
                {"red": 0.92, "green": 0.87, "blue": 0.98},
                {"red": 0.42, "green": 0.16, "blue": 0.66},
            ),
            # Dropdown list on Status column (D2:D500)
            {
                "setDataValidation": {
                    "range": {
                        "sheetId": tab_id,
                        "startRowIndex": 1,
                        "endRowIndex": end_row,
                        "startColumnIndex": 3,
                        "endColumnIndex": 4,
                    },
                    "rule": {
                        "condition": {
                            "type": "ONE_OF_LIST",
                            "values": [
                                {"userEnteredValue": "Applied"},
                                {"userEnteredValue": "Online"},
                                {"userEnteredValue": "Interview"},
                                {"userEnteredValue": "Offer"},
                                {"userEnteredValue": "Rejected"},
                            ],
                        },
                        "showCustomUi": True,
                        "strict": False,
                    },
                }
            },
        ]

        # 9. Apply fixed pixel widths for every column
        for idx, width in enumerate(col_widths):
            requests.append(
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": tab_id,
                            "dimension": "COLUMNS",
                            "startIndex": idx,
                            "endIndex": idx + 1,
                        },
                        "properties": {"pixelSize": width},
                        "fields": "pixelSize",
                    }
                }
            )

        # Clear existing conditional format rules first so re-runs don't stack duplicate rules
        existing_rules = next(
            (
                s.get("conditionalFormats", [])
                for s in meta.get("sheets", [])
                if s.get("properties", {}).get("sheetId", 0) == tab_id
            ),
            [],
        )
        delete_requests = [
            {"deleteConditionalFormatRule": {"sheetId": tab_id, "index": 0}}
            for _ in existing_rules
        ]

        service.spreadsheets().batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"requests": delete_requests + requests},
        ).execute()