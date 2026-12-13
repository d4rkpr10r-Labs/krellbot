"""Look up local forecast holdouts without revealing outcomes to callers."""

from krellbot.application.forecast_split import _groups, _read
from krellbot.application.forecasts import ForecastRegistry
from krellbot.execution.family_risk import archived_limits, policy
from krellbot.storage.read_only import read_sqlite_snapshot


def withheld_events(home):
    """Block original sealed identities, later masked rows and related events before simulation or export."""
    registry = ForecastRegistry(home)
    masked = [row for row in registry.rows() if row["outcome"] == "withheld"]

    def sealed(db):
        saved = _read(db)
        if saved is None or saved[2]:
            return [], []
        data = saved[0]
        revision, current = policy(db)
        limits = archived_limits(db, data["family_revision"])
        if revision != data["family_revision"]:
            limits.extend(current)
        return data["test"] + data["purged"], [limit["events"] for limit in limits]

    frozen, links = read_sqlite_snapshot(registry.path, sealed, missing=([], []))
    rows = masked + frozen
    markets = {(r["provider"], r["market_id"]) for r in rows}
    resolve = _groups(links)
    events = {resolve(r["provider"] + ":" + r["event_ticker"]) for r in rows if r.get("event_ticker")}

    def blocked(anchor):
        return (anchor["provider"], anchor["market_id"]) in markets or resolve(
            anchor["provider"] + ":" + anchor["event_ticker"]
        ) in events

    return blocked
