# 0951 — Experiment manifest v1

## Context

Two paper runs can end with identical balances after different decisions. A portable experiment needs an ordered record of the actions, inputs and assumptions. A source workstation may also have a locked holdout.

## Options

A terminal P&L loses sequence information. An archive of a workspace risks leaking local data and would depend on paths and databases. A closed JSON schema can describe a run without shipping its market data.

## Decision

Bind canonical spot or event pack bytes, engine and Python versions, the release dependency lock digest, provider, market, the spot timeframe the run used, input digest, inclusive range, costs, initial state and any disjoint spot holdout. Costs use the names the engines record: research's spot fee model and the prediction replay's fill, fee and queue models. Record each step in time order with decisions, fills, fees, cash and settlement. Seal the entire manifest with SHA-256. Keep the schema and semantic checks together in the Python package. Export privacy checks and explicit verification are separate operations.

## Consequences

The v1 scope is a single instrument starting flat: spot research runs that score outside any holdout lock, and exact replays of a saved prediction pack. Decimal strings and a deterministic JSON encoding avoid conversion loss. The source checkout, wheel and frozen binary identify their own uv.lock, normalizing only CRLF to LF. A dependency update changes verification identity automatically. Without a lock, building a manifest refuses. Reading one never needs the local lock. An untrusted author can reseal a fabricated record. A valid hash never authenticates inputs, qualifies paper trading for live use or authorizes a run.

## Reversal

Add a versioned reader when widening the instrument or starting-state model. Retain the original v1 canonical encoding for historical checks.
