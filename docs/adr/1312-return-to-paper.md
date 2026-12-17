# 1312 · Return to a saved paper run from Welcome

## Context

The launcher can select a new loopback port after a restart. Wizard dismissal
belongs to the browser origin, while paper runs belong to the local home.
A returning user can see Welcome even when a paper position still exists.

## Decision

After the loopback session succeeds, use the existing read-only fleet view
on Welcome. Offer **Open saved paper runs** only for an armed fleet with
a paper deployment. Paused entries still count. The button records a skip
and opens Run. It does not start, resume, or check a strategy.

Automatically dismissing Welcome would override the person's choice and
could hide onboarding on a shared machine. Pinning a port would tie
recovery to port availability. Neither is needed.

## Consequences and reversal

The extra read does not block setup. A failed or late read cannot navigate.
The saved run may change after that read, so Run loads its current state.
To reverse this decision remove the optional shortcut and its read.
No stored run or browser-state migration is required.
