# 1163. Check each recording's trading hours and settlement unit

## Context and options

A capture can finish after opening while its market update or book still
predates trading. A later fill can then rely on a decision made with
unavailable depth. A recording can also use the wrong settlement unit
consistently. Checking only the local clock or only agreement between rows
would admit both errors.

## Decision

Use the same validation for preview and isolated replay, before creating
a ledger. Every frame uses its venue's settlement unit, USD for Kalshi and
pUSD for Polymarket. Require an eligible ordinary binary market for any
book. On an open contract check the market read, book read when present
and capture against that frame's trading hours. The opening instant is
eligible. The closing instant is too late.

Keep missing books visible as missing evidence. Without a book the paper
engine can report the original refusal on unsupported terms. Inactive and
final observations remain available for status and settlement after trading
ends. Keep the existing settlement checks, token binding and historical
fee readers. Validate streamed frames before unloading their depth.

## Consequences and reversal

An invalid observation rejects the selected range. Skipping it could
silently change the order that fills. Valid recordings retain their bytes
and receipt identities. To support new trading sessions or settlement
units, version the provider interpretation and retain these rules for
earlier recordings. No migration or change to armed runs is required.
