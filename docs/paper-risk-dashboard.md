# Paper risk dashboard

On **Run**, select **Advanced** and open **Paper risk dashboard**. Refresh pools for current local balances and observed prices. Refresh risk checks to read the latest protection decisions, freeze and saved caps. Each section reports its own availability.

**Spot entry protections** shows the latest recorded decision per armed run. The first check after a run starts or its rules change establishes evidence. A lock ending at a particular time requires a qualifying market bar. A clear check still leaves all other entry controls in force.

**Global paper loss** starts without limits. Add a currency and a positive loss amount, then save. USD, USDT and pUSD have separate limits. The age setting determines when current values expire. Saving checks the policy immediately. Breaching any limit or losing required evidence freezes new entries across the home. Removing a limit and saving does not release a freeze. Use Operations after addressing its cause.

**Event family risk** shows the recorded exposure for each provider event. Group related event IDs on separate lines and enter a market count cap plus a maximum loss for each currency. Zero is allowed. Save after adding, editing or removing families. A new purchase must fit every applicable cap, including reservations and fees. A cap does not unwind a position.

An edit applies only when saved. Another editor's change causes a conflict. Reload the saved settings before making a fresh edit. Closing the dashboard discards unsaved changes.
