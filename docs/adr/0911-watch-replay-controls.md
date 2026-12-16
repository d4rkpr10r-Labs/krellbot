# 0911 · Let operators review a watched recording before using it

## Context

Saving a contract and observing public markets are separate actions. A saved pack also has an exact market, dated forecast and limits. Moving current public quotes into its historical replay without review would obscure what was known at the time.

## Decision

Give each watched provider a single explicit action for up to five due captures. Keep capture independent of saving, coverage checks, download and replay. Opening a saved strategy makes no additional provider request. The operator can inspect a local sequence range, check its contract and native identifiers, and download it or use it in that pack's replay.

Reuse the recording preview and the bounded file import path. Require the reviewed sequence endpoints and digest again at download. Keep the reviewed recording digest on the replay form and recheck it in the replay engine. No armed strategy is changed.

## Limits and reversal

A capture attempt can require several public reads. Gaps, changes of terms, missing depth and hidden outcomes can prevent a review or leave a replay unfilled. The exact saved forecast must already apply by the first observation. The file path works without the watch controls and the controls can be removed without migrating storage.
