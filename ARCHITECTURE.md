# Architecture

## Runtime and trust boundary

```mermaid
flowchart LR
  C[ChatGPT / MCP client] -->|HTTPS + MCP bearer| G[MCP gateway<br/>no Telethon/session/api_hash]
  subgraph Backend[private backend network]
    G -->|HTTP + reader bearer| R[TG reader<br/>allowlisted read API]
    R --> D[(SQLite WAL + FTS5)]
    R --> S[(Telethon session)]
  end
  R -->|MTProto read calls| T[Telegram public channels]
```

The gateway is the only public application service. `tg-reader` is never host-published in
Compose. The private `backend` network is internal; reader additionally joins a dedicated
`telegram_egress` bridge used only for outbound MTProto. It has no published port and the
gateway does not join it. This explicit egress network is required because a Docker
`internal: true` network has no Internet route. `PublicTelegramReader` is the domain capability
boundary: business code receives no raw `TelegramClient`. The adapter exposes only
public-channel resolve/history/get/discovery.

## Sync sequence

```mermaid
sequenceDiagram
  participant M as MCP/CLI
  participant Q as Sync queue
  participant R as PublicTelegramReader
  participant D as SQLite
  M->>Q: enqueue bounded request
  Q-->>M: run_id + queued
  loop sequential channels
    Q->>R: resolve public entity
    R-->>Q: validated Channel only
    Q->>R: iterate newest to oldest
    Q->>D: normalize + upsert batches
    Q->>D: commit channel result
  end
  Q->>D: completed/partial/failed
```

One worker owns one queue and uses conservative Telegram concurrency. Transactions are
per-channel. A large FloodWait defers that channel and processing continues. On startup both
stale `running` and `queued` records become `interrupted`; v1 does not replay unknown work.

## Search flow

```mermaid
flowchart LR
  I[validated filters] --> B[safe FTS literal builder]
  B --> Q[bound SQL parameters]
  Q --> F[(FTS5 unicode61)]
  F --> J[join channel metadata]
  J --> P[HMAC cursor + text bound]
```

FTS never causes a Telegram request. General queries, any/all keywords, and phrases become
quoted FTS literals; metadata/date values are bound parameters. `relevance` uses FTS5 BM25.

## MCP flow

```mermaid
sequenceDiagram
  participant C as MCP client
  participant G as Gateway
  participant R as Reader REST
  C->>G: /mcp + bearer
  G->>G: validate and clamp arguments
  G->>R: X-Request-ID + internal bearer
  R->>R: local search or allowlisted live read
  R-->>G: bounded DTO or safe error
  G-->>C: tool result
```

## Data model

```mermaid
erDiagram
  CHANNELS ||--o{ MESSAGES : caches
  SYNC_RUNS ||--o{ CHANNEL_SYNC_RESULTS : audits
  CHANNELS ||--o{ CHANNEL_SYNC_RESULTS : reports
  CHANNEL_CANDIDATES }o--o| CHANNELS : explicit_approval
  MESSAGES ||--|| MESSAGES_FTS : indexes
  SCHEMA_METADATA ||--|| ALEMBIC_VERSION : describes
```

`(channel_id, telegram_message_id)` is unique. FTS triggers mirror insert/update/delete.
`content_hash=SHA-256(NFKC/casefolded text)` supports only exact repost detection.

## Explicit design decisions

- NFKC plus casefold is used while preserving `. + # / -`; original text is unchanged.
- Preview results are not cached and never alter the registry.
- Registry `remove` disables to preserve cache; `purge --yes` deletes cached history but retains
  the registry row and sync audit references.
- Deleted posts cannot be comprehensively detected without updates; cached records remain unless
  an explicit fetch later proves absence.
- Rate limiting is in-process because v1 is single-instance; restarts reset its window.
- Reader startup without a session is degraded: health/local search work, live reads fail.
- No scheduler, automatic URL fetch, semantic embeddings, media download, or realtime updates.
- The Alembic reader entrypoint migrates before serving; migration failure stops the container.
- Compose adds a reader-only egress bridge instead of the literal “backend only” topology from
  the specification; otherwise Telegram is unreachable from an internal Docker network. No
  inbound reader exposure is added.
