# 0407 · Limit the optional Kalshi handshake to one market data endpoint

**Context** A websocket server can refuse an unauthenticated book subscription even when the REST equivalent is public.

**Options** Require an account for all users, reuse trading credentials, or let an operator explicitly select a separately provisioned market data identity.

**Decision** Keep subscriptions keyless by default. Only the opt-in worker may read the dedicated OS keyring service. Bind the RSA-PSS request to the fixed timestamp, GET and websocket path on the exact TLS host. The synchronous transport does not follow redirects. Disable proxy discovery and transport header logging. Only the book channel is available. Missing or rejected authorization falls back to the same budgeted public REST path.

**Consequences** No new credential storage, live permission, paper evidence, or remote configuration route exists. An operator must restrict the provisioned key at the provider. The workstation cannot establish its permissions from an ID. Tests use a fake keyring, mocked signer and fake socket.

**Reversal** Unset the process opt-in to disable the handshake without changing any recording or ledger.
