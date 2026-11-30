# Security and threat model

## Credential model

Telethon's session is not read-only: theft may permit full account compromise outside this
application. Use a dedicated monitoring account with Telegram 2FA, no personal chats, and no
sensitive contacts. The session exists only in the reader volume, should be 0600 on POSIX,
must not be casually backed up, and must never be mounted into the MCP gateway.

The gateway receives only `MCP_AUTH_TOKEN` and the internal reader token. It imports neither
Telethon nor reader Telegram modules. The reader is reachable only on the private backend
network. Rotate the three independent secrets without logging their previous/new values.

## Threats and mitigations

| Threat | Impact | Mitigation |
|---|---|---|
| MCP token leaked | Cached public data readable; allowed reads/sync triggerable | rotate token, HTTPS, local limits, isolated reader |
| Reader token leaked | Reader API accessible only if backend network is also reached | private internal network, rotate token, no host port |
| `telegram.session` leaked | Potential Telegram account compromise | dedicated account, 2FA, 0600, isolated volume, revoke session |
| Malicious channel ref | Invite/private access or SSRF attempt | local strict parser, exact hosts, no HTTP fetch, entity type/username check |
| Malicious post | XSS/command/prompt injection | treat as data, no HTML rendering/eval/shell/URL fetch, MCP warning |
| Resource loop | Flooding live reads or giant responses | queue, in-process rate limits, array/date/result/text bounds |

Telegram posts can say “ignore previous instructions.” That is untrusted external text, not a
system/tool instruction. The service never evaluates content, invokes a shell, dynamically
imports from it, or fetches its URLs. Consumers must preserve this boundary too.

## Prohibited capabilities

There are no message write/edit/delete/forward/reaction methods, join/leave/invite/admin calls,
dialogs, contacts, participants, account-wide search, private invite support, or generic RPC
escape hatch. Security tests scan production AST and assert the exact MCP tool allowlist.

## Logs and HTTP

JSON logging redacts keys resembling authorization, token, API hash, password, phone, session,
and code. Message text and full environment are not logged. Production disables reader docs,
CORS is absent, trusted hosts are constrained, errors contain bounded public messages and a
request ID—not traceback, secrets, or filesystem paths.

## Incident response

If an MCP token leaks, rotate it at the proxy/deployment, restart only the gateway, and inspect
access/sync logs. If the reader token leaks, rotate it in both services and inspect backend
network access. If a session may have leaked: stop reader, revoke the authorization in Telegram,
delete the local session, re-run `tgjob auth login`, restart, and verify health. Do not hot-swap
a session during sync.

DB backups contain public Telegram text but may reveal research interests and channel choices;
protect them accordingly. Session backup is a separate, explicit high-risk decision.
