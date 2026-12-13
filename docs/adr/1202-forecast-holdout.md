# 1202 · Hold out complete related event groups

**Context** The same proposition can have multiple contracts, venues and lead times. Splitting individual rows can leak the outcome or include settlement ticks in the features.

**Options** Random rows and independent provider splits both admit related contracts into both partitions. Form connected components of provider events and all explicit family links before time ordering.

**Decision** Seal a versioned snapshot in a transaction with its family-policy revision, cutoff and embargo. Training requires the entire eligible event interval to end strictly before the embargo. If a component contains later declarations, withhold the whole component from training. Use only test rows whose source and declaration both meet the cutoff. Purge unverified and overlapping cases. Feature observations must precede declaration and closure and contain no settlement evidence.

**Consequences** The first split in this registry is immutable. List reads withhold nontraining targets while sealed. A matching digest reveals that exact cohort once. Reading the same reveal again is idempotent. An application lock cannot conceal public results the operator has already seen. The snapshot fixes the evaluation population, not the operator’s prior knowledge.

**Reversal** Preserve the version 1 identity and reveal history. A new split protocol must exclude previously revealed groups from independent testing.
