# 0501 · Chat delivery and unusual activity

**Context** Alert endpoints contain credentials. Operations can collect private reasons and account references.

**Options** Send complete alerts to arbitrary URLs or send an allowlisted name to provider-specific endpoints.

**Decision** Reuse per-occurrence delivery, with individual subscriptions per chat service. Accept provider destinations from the process environment only. Send a static label over HTTPS. Treat a change of at least ten percentage points between two consecutive watched YES midpoints as unusual activity.

**Consequences** The local view supplies detail. Each sender needs its own environment configured. The trigger requires two usable books and makes no claim about tradability. Its latest record per market expires from Operations after a day.

**Reversal** Clear chat subscriptions. Legacy desktop and email settings, delivery records and alert acknowledgement still work independently.
