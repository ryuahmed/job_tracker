from datetime import datetime, timedelta, timezone

from src.config import Settings
from src.stage1_gmail.client import GmailClient
from src.stage1_gmail.parser import EmailParser
from src.storage.sqlite_store import SQLiteStore

JOB_SEARCH_QUERY = (
    '(application OR applied OR interview OR candidate OR assessment OR "coding challenge" '
    'OR "thank you for applying" OR "your application" OR "application received" '
    'OR Bewerbung OR Vorstellungsgespräch OR Absage OR Eingangsbestätigung)'
)


class GmailFetcher:
    def __init__(self, settings: Settings, store: SQLiteStore):
        self.settings = settings
        self.store = store
        self.client = GmailClient(
            credentials_path=settings.gmail_credentials_path,
            token_path=settings.gmail_token_path,
        )
        self.parser = EmailParser(settings)

    def _build_incremental_query(self) -> str:
        last_epoch = self.store.get_last_sync_epoch()
        if last_epoch is None:
            cutoff = datetime.now(timezone.utc) - timedelta(
                days=self.settings.initial_lookback_days
            )
            after_ts = int(cutoff.timestamp())
        else:
            # 2-minute overlap buffer; SQLite deduplicates by message_id
            after_ts = max(0, last_epoch - 120)

        return f"after:{after_ts} {JOB_SEARCH_QUERY}"

    def sync(self) -> int:
        run_started_epoch = int(datetime.now(timezone.utc).timestamp())
        query = self._build_incremental_query()
        message_ids = self.client.search_message_ids(query)

        # Process oldest -> newest so status progression (Applied -> Interview -> Offer/Rejected) stays accurate
        new_count = 0
        for msg_id in reversed(message_ids):
            if self.store.is_email_processed(msg_id):
                continue

            raw_msg = self.client.get_full_message(msg_id)
            event = self.parser.parse(raw_msg)
            if event is None:
                continue
            self.store.record_email_and_upsert_job(event)
            new_count += 1

        self.store.set_last_sync_epoch(run_started_epoch)
        return new_count