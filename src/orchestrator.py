from src.config import Settings
from src.storage.sqlite_store import SQLiteStore
from src.stage1_gmail.fetcher import GmailFetcher
# from src.stage2_pdfs.linker import PdfLinker
# from src.stage3_gemini.tierer import JobTierer
from src.stage4_export.exporter import SheetExporter


class JobTrackerOrchestrator:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.settings.ensure_dirs()

        self.store = SQLiteStore(self.settings.db_path)
        self.stage1_gmail = GmailFetcher(self.settings, self.store)

        # self.stage2_pdfs = PdfLinker(self.settings, self.store)
        # self.stage3_gemini = JobTierer(self.settings, self.store)
        self.stage4_export = SheetExporter(self.settings, self.store)

    def run(self) -> None:
        print("=== Starting Job Application Tracker ===")

        print("[1/4] Syncing Gmail application updates...")
        new_emails = self.stage1_gmail.sync()
        print(f"      Processed {new_emails} new email(s).")

        # print("[2/4] Linking unlinked job description PDFs...")
        # linked_pdfs = self.stage2_pdfs.sync()
        # print(f"      Linked {linked_pdfs} PDF(s).")

        # print("[3/4] Running Gemini tiering...")
        # if self.settings.enable_gemini_tiering:
        #     tiered = self.stage3_gemini.sync()
        #     print(f"      Tiered {tiered} job(s).")
        # else:
        #     print("      Skipped (ENABLE_GEMINI_TIERING=false).")

        print("[4/4] Exporting tracker...")
        output_target = self.stage4_export.export()
        print(f"      Exported to: {output_target}")

        print("=== Done ===")


def main() -> None:
    settings = Settings()
    orchestrator = JobTrackerOrchestrator(settings)
    orchestrator.run()


if __name__ == "__main__":
    main()