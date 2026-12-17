# 1311 · Bind workstation pair decisions to the native outcomes

## Context

A declared review names market IDs and terms. Replacing both a Polymarket book and its market mapping with different, internally consistent tokens could carry an earlier approval across the change. A textual review alone cannot verify that identity.

## Decision

The workstation uses dedicated native-v2 routes and the exact review header `native-pair/v2`. Keep the original batch bytes for duplicate-field validation. The server derives the event, series, recorded YES label, payoff currency and the complete Polymarket instrument from the observations. Validate the book against that instrument. Combine those fields and both declarations in a separate digest domain. Titles remain display and discovery text.

Review needs current contracts at the supplied study time and explicit consent. Each paired study must reproduce the local approval digest from the observations and present that same digest. Changing a condition, outcome order or YES label needs fresh consent. Prices and quantities can vary. Fees and depth are checked at use. Rejection revokes the exact reviewed identity.

## Consequences and reversal

Version 1 keeps its declaration-only review digest and study hash. Its extra `review_scope` response field identifies that limited scope outside the original study hash. The version 2 result includes its scope inside the hashed data. A declaration-only review never supplies native consent. These are checks on supplied evidence. They cannot authenticate a local file against either provider.

Removing the new routes requires disabling the workstation flow until it has a compatible reviewer. Do not translate version 1 approvals into version 2 approvals.
