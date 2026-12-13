# ADR 1309 · Rebuild a study from its local joint replay

## Context and options

A joint v3 pack and a spot plus event file already contain every input
for a one-decision BTC study. Manually copying values into a separate
cases array risks changing a clock or a risk limit. Bundling the source
data with a study would require redistribution rights.

## Decision

Accept a local revision ID and previous receipt digest with an explicit
study action. Load the owned, unarmed v3 revision and reconstruct the
ordinary study case from the original inputs using the same function
as joint replay. Compute the three alternatives once. Derive the joint
receipt from that report and compare its digest before returning evidence.
Draft inspection remains independent and inert.

## Consequences and reversal

The operator keeps the v3 pack and recording separate. The receiving
home must check the same inputs, clocks and local holdouts. A single case
shows its effect and skips with aggregate scores withheld. There is no
new pack or transfer schema, execution permission or stored study.
Removing the optional joint header and nested controls preserves existing
study files and both independent workflows.
