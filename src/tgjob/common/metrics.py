from prometheus_client import Counter, Histogram

MESSAGES_FETCHED = Counter("telegram_messages_fetched_total", "Telegram messages fetched")
MESSAGES_INSERTED = Counter("telegram_messages_inserted_total", "Telegram messages inserted")
MESSAGES_UPDATED = Counter("telegram_messages_updated_total", "Telegram messages updated")
CHANNELS_SYNCED = Counter("telegram_channels_synced_total", "Telegram channels synced")
CHANNEL_SYNC_ERRORS = Counter("telegram_channel_sync_errors_total", "Channel sync failures")
FLOOD_WAIT_SECONDS = Counter("telegram_flood_wait_seconds_total", "Telegram FloodWait seconds")
SYNC_RUNS = Counter("telegram_sync_runs_total", "Telegram sync runs")
SYNC_DURATION = Histogram("telegram_sync_duration_seconds", "Telegram sync duration")
SEARCH_REQUESTS = Counter("search_requests_total", "Local search requests")
SEARCH_DURATION = Histogram("search_duration_seconds", "Local search duration")
DISCOVERY_REQUESTS = Counter("discovery_requests_total", "Channel discovery requests")
