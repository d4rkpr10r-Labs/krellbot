# ADR 0902 · Bind saved and effective event strategies separately

ADR 0018 requires named hash domains. Reusing a single configuration digest
would hide the original when a user adjusts a cap. Sending the full saved
forecast with each exported receipt would disclose free text.

Record digests of the original and effective canonical packs, the recording,
the scenario, ordered events, isolated account and metadata. Version the
scenario and evidence objects independently. The scenario identifies the
validated inputs, models and numeric edits. It cannot change the instrument
or forecast source. Keep v1 recording bytes and the manual strategy hash
unchanged. Expose only selected metadata, controlled model names, hashes and
validated edits in the evidence file.

Hash the ordered events and the account as the response returns them.
Every event records the effective pack revision, and so does every order.
A variant's ordered-event digest therefore never matches the exact replay's,
and its account digest differs whenever the variant places an order, even if
no decision or amount changed. An account without orders records no revision.
The effective pack and scenario digests name the changed input. Read a
changed decision or amount from the event and account values. Leaving the
revision out would make these digests cover a projection instead of the
returned response.

A recipient needs the local inputs to reproduce the result. A digest never
grants permission to import or execute a strategy. The UI can withdraw
variant controls and the separate evidence response without modifying any
stored account or pack.
