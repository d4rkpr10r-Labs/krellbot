# 1017. Confirm the watched run before enabling Pause

## Context

On opening Guided Run, the list could report On before an immediately
available status arrived for the selected market. The control was still
disabled. An incomplete reply or failed refresh could also leave a previous
answer in control of the button.

## Decision

Give an already resolved status precedence over the list, using the shared
Guided Watch change in F-02a. Keep a list fallback for slow reads. Require
an armed status for the selected venue and pair, explicit paper mode, an
explicit unpaused setting and the client that read it before allowing Pause.
A client change invalidates an earlier answer on the first render.

## Consequences

A confirmed setting on the same client remains usable during an ordinary
background refresh. A failed reply removes that ability. The existing
pending, uncertain and confirmed command guards still require a subsequent
matching read before retry. There is no automatic pause request.

## Reversal

A replacement screen must retain the distinction between list context and
the current run's eligibility to receive an action.
