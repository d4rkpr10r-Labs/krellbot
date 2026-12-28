"""Record the rehearsal, or a spot or event pack on local data, as a portable experiment draft (X-10; ADR 0611).

Research's export route (:mod:`krellbot.api.experiments`) and the MCP ``draft_experiment`` tool
(:mod:`krellbot.agent.tools_drafts`) both call :func:`export`, so the two give the same draft and the same refusals.
Each checks the fields' shape and sizes first, against :data:`EXPORTS` and :data:`LIMITS`, before anything is parsed.

Nothing is written to the home. Export records as `record` does: a spot pack meets the home's holdout lock, and only
under the locked pack's id, so a copy under another id is not checked. An event pack meets the home's sealed forecast
holdout (ADR 0829).
"""

from __future__ import annotations

import hashlib

from krellbot.application import experiment_answers as answers
from krellbot.application import experiment_transfer as transfer
from krellbot.application.experiment_verifier import ExperimentRefused, csv_attachment, record
from krellbot.pack.formats import pack_format

SETTINGS = ("starting_cash", "fee_bps", "slippage_bps", "slippage_mult")
# The fields of each export, which depend on its source.
EXPORTS = {
    "rehearsal": frozenset({"source"}),
    "event": frozenset({"source", "pack", "data"}),
    "spot": frozenset({"source", "pack", "data", *SETTINGS}),
}
# Each field's limit in UTF-8 bytes, checked before the field is parsed: a file's as the experiment reads check it.
LIMITS = {
    "pack": answers.FILE_LIMITS["pack"],
    "data": answers.FILE_LIMITS["data"],
    "source": 64,
    **dict.fromkeys(SETTINGS, 64),
}
# A pack of the other source's kind. The library reads one as settings it cannot use, so these words say which it is.
_OTHER_PACK = {
    "spot": ("event_contract", "This is a prediction pack, not a spot pack."),
    "event": ("spot", "This is a spot pack, not a prediction pack."),
}
# The rehearsal's costs: research's own defaults for its venue (Kraken's paper taker fee, 5 bps of slippage at
# 1x) and the rehearsal's 10,000 starting cash.
_REHEARSAL_CASH = "10000"
_REHEARSAL_COSTS = {
    "fill_model": "next_open",
    "fee_model": "taker, per side",
    "fee_bps": 40,
    "slippage_bps": 5,
    "slippage_mult": "1",
}
INVALID_REQUEST = (400, "invalid_request", "Send one JSON object of text fields, without query parameters.")
EXPORT_INVALID = "Krellbot could not record this experiment. Check the files and the settings."


class Refused(Exception):
    """A fixed answer: ``args`` are the route's status, the code and the fixed words."""


def _parsed(text: str):
    """A pack or data file, read as the manifest reads JSON (``experiment_answers.parsed``)."""
    try:
        return answers.parsed(text)
    except answers.FileRefused:
        raise Refused(400, "invalid_file", answers.INVALID_FILE) from None


def _data(pack, text: str):
    """The data for ``pack``: a spot pack's Research CSV, read as the attachment it stands for, or one JSON file."""
    if answers.is_research_csv(pack, text):
        return csv_attachment(pack, text)
    return _parsed(text)


def _basis_points(text: str) -> int:
    if not (text.isascii() and text.isdigit() and len(text) <= 5):
        raise ValueError("Invalid spot settings.")
    return int(text)


def export(home, fields: dict[str, str]) -> dict:
    """A draft of the rehearsal or of local files, recorded on this home and never saved.

    ``fields`` are text fields of one of the shapes :data:`EXPORTS` names, each within its :data:`LIMITS`: the
    caller checks both. Answers ``{"document", "sha256", "draft"}``, or raises :class:`Refused`.
    """
    try:
        source = fields["source"]
        if frozenset(fields) != EXPORTS.get(source):
            raise Refused(*INVALID_REQUEST)
        if source == "rehearsal":
            pack, data = transfer.sample()
            body = record(home, pack, data, starting_cash=_REHEARSAL_CASH, costs=dict(_REHEARSAL_COSTS))
        else:
            pack = _parsed(fields["pack"])
            data = _data(pack, fields["data"]) if source == "spot" else _parsed(fields["data"])
            if pack_format(pack) == _OTHER_PACK[source][0]:
                raise Refused(400, "invalid_experiment", _OTHER_PACK[source][1])
            if source == "event":
                body = record(home, pack, data)
            else:
                costs = {
                    "fill_model": "next_open",
                    "fee_model": "taker, per side",
                    "fee_bps": _basis_points(fields["fee_bps"]),
                    "slippage_bps": _basis_points(fields["slippage_bps"]),
                    "slippage_mult": fields["slippage_mult"],
                }
                body = record(home, pack, data, starting_cash=fields["starting_cash"], costs=costs)
        document = transfer.export(body)
        draft = transfer.inspect(document)
    except ExperimentRefused as exc:
        raise Refused(409, "experiment_refused", answers.refusal(exc.code, "no draft was made")) from None
    except answers.REFUSED_INPUT as exc:
        raise Refused(400, "invalid_experiment", answers.public(exc, EXPORT_INVALID)) from None
    # Canonical JSON is ASCII, so the text is the draft's exact bytes.
    return {"document": document.decode("ascii"), "sha256": hashlib.sha256(document).hexdigest(), "draft": draft}
