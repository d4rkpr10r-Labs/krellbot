# Paper risk dashboard

On **Run**, select **Advanced** and open **Paper risk dashboard**. Refresh pools for current local balances and observed prices. Refresh risk checks to read the latest protection decisions, freeze and saved caps. Each section reports its own availability.

**Spot entry protections** shows the last recorded check for each armed paper run. Until the first check after a run starts or its rules change, the run shows Unknown. A lock lifts at the first market bar at or after the time shown. A lock from a closed trade that could not be verified says so. If a check could not read its rules or records, the run shows Unknown and new buys held. If the journal cannot be read, every run shows Unknown. A clear check still leaves all other entry controls in force.

**Global paper loss** starts without limits. Add a currency and a positive loss amount, then save. USD, USDT and pUSD have separate limits. The age setting determines when current values expire. Saving checks the policy immediately. Breaching any limit or losing required evidence freezes new entries across the home. Removing a limit and saving does not release a freeze. Use Operations after addressing its cause.

**Event family risk** shows the recorded exposure for each provider event. Group related event IDs on separate lines and enter a market count cap plus a maximum loss for each currency. Zero is allowed. Save after adding, editing or removing families. A new purchase must fit every applicable cap, including reservations and fees. A cap does not unwind a position.

An edit applies only when saved. Another editor's change causes a conflict. Reload the saved settings before making a fresh edit. A failed refresh keeps unsaved edits. Closing the dashboard discards them.
