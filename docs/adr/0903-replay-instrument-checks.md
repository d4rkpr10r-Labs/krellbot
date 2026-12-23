# ADR 0903 · Record and check the Polymarket token mapping on replay

A provider read checks that each CLOB book carries its outcome's token and
condition, but the earlier recording kept only the ladders. Replay could not
tell which token mapping a recording was captured under, or whether all of
its frames shared one.

Store the condition ID, YES and NO token IDs and protocol version from the
Gamma market read with each Polymarket frame. Store with each book the
mapping from the separate Gamma read that selected and checked its two CLOB
books. Capture refuses the observation (502) when the two reads disagree.
Replay requires the first frame's identifiers to be canonical for the
recording's market, in the form a public read returns, and every frame and
book to carry exactly that mapping. Polymarket frames and books therefore
gain a required `instrument` key under the unchanged v1 format name. For both
providers, replay also refuses a market identity with extra fields, a change
of event, series or payoff currency between frames, and a depth level with
any field besides price and quantity. Kalshi files that fail these checks
were accepted before and are now refused. An optional expected recording
SHA-256, compared without regard to letter case, refuses a recording whose
content differs from the one that produced that digest.

These checks detect frames or books captured under different condition or
token IDs, a mapping that changed between the two capture reads, and
malformed identifiers. They do not detect an edit that keeps one canonical
mapping throughout. The mapping is a label stored beside the ladders, not
tied to each ladder, and replay makes no provider read to confirm it.
Swapping the YES and NO ladders in every book still replays and can change
the fills. Swapping the YES and NO token IDs in every frame and book also
still replays. Only the expected recording SHA-256 detects these edits, and
only when it was taken from the original recording.

Inferring missing tokens from today's market could invent historical
evidence. Replay therefore refuses an older Polymarket file without these
IDs before any decision and asks for a new capture. The recording panel
exports only recordings it captured: an imported file is already the user's
copy, and exporting would re-serialize its parsed JSON, keeping only the
last of duplicate properties and respelling numbers such as 1.0, so the copy
could replay where the original is refused. Timestamps, cap checks, local
replay isolation and paper order matching are unchanged. A future format can
replace these bindings with versioned equivalents while retaining a reader
for this one.
