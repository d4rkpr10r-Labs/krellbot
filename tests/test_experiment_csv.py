"""Attach the CSV Research saves for a spot dataset in place of a candle JSON (X-10b, ADR 0716).

Research's own writer makes each CSV here, and real requests carry it through the loopback routes into unrelated
homes. A CSV stands for the krellbot.candles.v1 file with the same text: the pack's only market, the pack's timeframe
and each row's time and amounts. So both make one draft, and either one verifies it. Planted values are named CANARY.
All candles are synthetic test data, not market data.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from decimal import Context, Decimal, localcontext
from pathlib import Path

import pytest

from krellbot.api import experiments as api
from krellbot.application import experiment_verifier as verifier
from krellbot.application.experiment_causality import diagnose
from krellbot.application.experiment_verifier import csv_attachment, record
from krellbot.data.cache import _render_csv, store_dataset_version
from krellbot.pack.model import Candle
from krellbot.research import experiment_manifest as manifest
from tests.test_experiment_api import CANARY, INVALID_FILE, SPOT, TOO_LARGE, _files, post, workstation
from tests.test_experiment_manifest import options
from tests.test_experiment_verifier import HOUR, candles, lock, nothing_runs
from tests.test_prediction_exact_replay import exact, tape
from tests.test_research_trace_fills import _pack

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("open", "high", "low", "close", "volume")
LAYOUT = (
    "Use the CSV exactly as Research saved it: its first line ts_ms,open,high,low,close,volume, then one row per bar,"
    " each ending in a line break."
)
ONE_MARKET = "A CSV names no market, so its pack must list exactly one. Use a krellbot.candles.v1 file with this pack."
CANDLE = "Invalid experiment candle."


def bars(data):
    """The candles as Research holds them, unchecked, so a broken series can be written too."""
    return [Candle(row["ts_ms"], *(Decimal(row[key]) for key in FIELDS)) for row in data["candles"]]


def written(data):
    """The text Research's writer saves for these candles: LF line breaks, `str()` of each Decimal."""
    return _render_csv(bars(data)).decode("ascii")


def spot(pack, data):
    return {"source": "spot", "pack": json.dumps(pack), "data": data, **SPOT}


def refused(code, words):
    return {"error": {"code": code, "message": words}}


def test_the_csv_research_saved_and_the_same_candles_in_json_make_one_draft_that_either_verifies(tmp_path):
    data = candles()
    path, _ = store_dataset_version(tmp_path / "research", "kraken", "SUIUSD", "1h", bars(data))
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    producer, sender = workstation(tmp_path / "producer")
    receiver, headers = workstation(tmp_path / "receiver")
    homes = (tmp_path / "producer", tmp_path / "receiver")
    before = {home: _files(home) for home in homes}

    status, answer_headers, made = post(producer, sender, "export", spot(_pack(), text))

    assert status == 200 and answer_headers["cache-control"] == "no-store"
    assert made == post(producer, sender, "export", spot(_pack(), json.dumps(data)))[2]
    assert made["draft"]["input_sha256"] == manifest.digest(data)
    # The draft holds no line of the CSV, no file name or file digest, and no market name.
    for private in (*text.splitlines(), path.name, hashlib.sha256(raw).hexdigest(), "kraken", "SUIUSD"):
        assert private not in made["document"]

    def check(attached):
        body = {"document": made["document"], "pack": json.dumps(_pack()), "data": attached}
        return post(receiver, headers, "verify", body)[::2]

    # Line breaks are not part of the candles, but each amount's precision is.
    for attached in (text, json.dumps(data), text.replace("\n", "\r\n")):
        status, checked = check(attached)
        assert (status, checked["result"]["status"]) == (200, "verified")
    assert check(text.replace(",100\n", ",100.0\n", 1)) == (
        400,
        refused("invalid_draft", "The original pack or data hash does not match."),
    )
    assert {home: _files(home) for home in homes} == before


def test_research_exponent_spellings_become_the_plain_amounts_a_json_file_holds(tmp_path):
    # As a venue sends them: text keeps its trailing zeros, and a float such as 1e-08 prints with an exponent.
    sent = [
        (0, "0.00000010", "0.00000012", "0.0000001", "0.00000011", "0.00000000"),
        (HOUR, "0.00000011", 1.3e-07, "0.00000011", "0.00000013", 1e-08),
        (2 * HOUR, "0.00000013", "0.00000013", "0.00000012", "0.00000012", "1234567890.123456789"),
    ]
    text = _render_csv([Candle(ts, *(Decimal(str(value)) for value in values)) for ts, *values in sent]).decode()
    assert all(spelling in text for spelling in (",1.0E-7,", ",1.3E-7,", ",1E-7,", ",0E-8\n", ",1E-8\n"))

    # Exact text, never a float: the last volume has more digits than a float keeps.
    assert csv_attachment(_pack(), text) == {
        **candles(()),
        "candles": [
            {"ts_ms": 0, "open": "0.00000010", "high": "0.00000012", "low": "0.0000001", "close": "0.00000011"}
            | {"volume": "0.00000000"},
            {"ts_ms": HOUR, "open": "0.00000011", "high": "0.00000013", "low": "0.00000011", "close": "0.00000013"}
            | {"volume": "0.00000001"},
            {"ts_ms": 2 * HOUR, "open": "0.00000013", "high": "0.00000013", "low": "0.00000012", "close": "0.00000012"}
            | {"volume": "1234567890.123456789"},
        ],
    }
    data = candles()
    data["candles"][0]["volume"], data["candles"][1]["volume"] = "0.00000001", "0.00000000"
    text = written(data)
    assert ",1E-8\n" in text and ",0E-8\n" in text
    app, headers = workstation(tmp_path)
    status, _, made = post(app, headers, "export", spot(_pack(), text))
    assert (status, made["draft"]["input_sha256"]) == (200, manifest.digest(data))
    # However long its exponent, a zero held with a positive one writes out as 0.
    data["candles"][1]["volume"] = "0"
    held = bars(data)
    held[1] = dataclasses.replace(held[1], volume=Decimal("0E+100"))
    text = _render_csv(held).decode("ascii")
    assert ",0E+100\n" in text
    assert csv_attachment(_pack(), text) == data


def test_the_callers_decimal_settings_cannot_change_how_an_exponent_reads():
    data = candles()
    data["candles"][0]["volume"] = "0.00000001"
    text = written(data)

    # str() spells an exponent by the context's capitals, here as 1e-8.
    with localcontext(Context(capitals=0)):
        assert csv_attachment(_pack(), text) == data


def test_the_market_and_timeframe_are_the_packs_and_either_kind_of_line_break_reads_the_same():
    pack = {**_pack(), "timeframe": "4h", "markets": [{"venue": "coinbase", "pair": "SUI-USD"}]}
    data = {**candles(timeframe="4h", spacing=4), "venue": "coinbase", "pair": "SUI-USD"}
    text = written(data)

    assert csv_attachment(pack, text) == data == csv_attachment(pack, text.replace("\n", "\r\n"))


def test_a_csv_not_as_research_saves_it_is_refused_in_fixed_words_before_anything_runs(tmp_path, monkeypatch):
    producer, sender = workstation(tmp_path / "producer")
    receiver, headers = workstation(tmp_path / "receiver")
    good = written(candles())
    made = post(producer, sender, "export", spot(_pack(), good))[2]
    nothing_runs(monkeypatch)
    head, *rows = good.splitlines()

    def lines(*items, end="\n"):
        return "".join(item + end for item in items)

    def amount(text):
        """The first row with its volume written as ``text``."""
        return lines(head, rows[0].rsplit(",", 1)[0] + "," + text, *rows[1:])

    def stamp(text):
        return lines(head, text + rows[0][1:], *rows[1:])

    cases = [
        "\ufeff" + good,
        good.replace("volume", "volume,CANARY", 1),
        good.replace(",volume", "", 1),
        good.replace("open", "Open", 1),
        good.replace(",open", ", open", 1),
        good.replace(",", ";"),
        good.replace(",", "\t"),
        lines(head, *rows[:-1], rows[-1] + "," + CANARY),
        lines(head, rows[0].rsplit(",", 1)[0], *rows[1:]),
        *map(amount, ['"100"', "=100", "+100", "-100", "@SUM(1)", "100 ", " 100", "\t100", ".5", "5.", "1,0"]),
        *map(amount, ["", "NaN", "Infinity", "inf", "0x64", "1_00", "\uff11\uff10\uff10", "1e-8", "10E-9", CANARY]),
        # `str()` never spells these so: it writes 0.1, 15, 1E-7, 1, 0, 0.000001 and 1E-999.
        *map(amount, ["1E-1", "1.5E+1", "1E-07", "1E+0", "0E+0", "1E-6", "1E-0999"]),
        *map(stamp, ["00", "+0", "-0", "0.0", "1E+3", " 0", "\u0660"]),
        lines(head, *rows[:3]) + lines(*rows[3:], end="\r\n"),
        lines(head, end="\r\n") + lines(*rows),
        good.replace("\n", "\r"),
        good[:-1],
        good + "\n",
        good + CANARY + "\n",
        good + head + "\n",
        good + "\x00",
        lines(head, rows[0], "", *rows[1:]),
    ]
    for text in cases:
        attached = {"document": made["document"], "pack": json.dumps(_pack()), "data": text}
        for app, sent, command, body, code in (
            (producer, sender, "export", spot(_pack(), text), "invalid_experiment"),
            (receiver, headers, "verify", attached, "invalid_draft"),
        ):
            status, answer_headers, answer = post(app, sent, command, body)
            assert (status, answer) == (400, refused(code, LAYOUT)), (command, text)
            assert answer_headers["cache-control"] == "no-store"
            assert CANARY not in json.dumps(answer)


def test_missing_repeated_unsorted_or_mixed_bars_are_refused_as_the_same_rows_in_json_are(tmp_path):
    app, headers = workstation(tmp_path)
    rows = candles()["candles"]
    other = candles(timeframe="4h", spacing=4)["candles"]
    unchecked = "Krellbot could not record this experiment. Check the files and the settings."
    for changed, words in (
        (rows[:2] + rows[3:], CANDLE),
        (rows[:3] + rows[2:], CANDLE),
        ([rows[1], rows[0], *rows[2:]], CANDLE),
        (rows[:3] + [{**row, "ts_ms": row["ts_ms"] + 3 * HOUR} for row in rows[3:]], CANDLE),
        (rows + rows, CANDLE),
        (rows + other, CANDLE),
        ([{**rows[0], "volume": "0.00000000000000001"}, *rows[1:]], CANDLE),
        ([{**rows[0], "volume": "10000000000000000"}, *rows[1:]], CANDLE),
        ([{**row, "ts_ms": row["ts_ms"] + 253402300800000} for row in rows], CANDLE),
        ([{**row, "ts_ms": row["ts_ms"] + 10**15} for row in rows], CANDLE),
        # Research writes these as 1E-999, 0E-999 and 1.00000000000000000000000000000000000E-8.
        ([{**rows[0], "volume": "0." + "0" * 998 + "1"}, *rows[1:]], CANDLE),
        ([{**rows[0], "volume": "0." + "0" * 999}, *rows[1:]], CANDLE),
        ([{**rows[0], "volume": "0.00000001" + "0" * 35}, *rows[1:]], CANDLE),
        # A high below the low fails the candle check itself, whose words the route does not pass on.
        ([{**rows[2], "high": "80"}, *rows[3:]], unchecked),
    ):
        data = {**candles(), "candles": changed}
        as_json = post(app, headers, "export", spot(_pack(), json.dumps(data)))[::2]
        as_csv = post(app, headers, "export", spot(_pack(), written(data)))[::2]
        assert as_csv == as_json == (400, refused("invalid_experiment", words)), changed
    # A Decimal held with a large exponent, which no JSON amount can spell.
    held = bars(candles())
    held[0] = dataclasses.replace(held[0], volume=Decimal("1E+100"))
    text = _render_csv(held).decode("ascii")
    assert ",1E+100\n" in text
    as_json = {**candles(), "candles": [{**rows[0], "volume": "1" + "0" * 100}, *rows[1:]]}
    assert post(app, headers, "export", spot(_pack(), text))[::2] == (400, refused("invalid_experiment", CANDLE))
    assert post(app, headers, "export", spot(_pack(), json.dumps(as_json)))[::2] == (
        400,
        refused("invalid_experiment", CANDLE),
    )
    empty = written(candles(()))
    assert post(app, headers, "export", spot(_pack(), empty))[::2] == (
        400,
        refused("invalid_experiment", "Invalid experiment data."),
    )


def test_a_pack_with_several_markets_takes_its_candles_as_json_not_as_a_csv(tmp_path):
    pack = {**_pack(), "markets": [{"venue": "kraken", "pair": "SUIUSD"}, {"venue": "coinbase", "pair": "SUI-USD"}]}
    app, headers = workstation(tmp_path)
    data = candles()

    assert post(app, headers, "export", spot(pack, written(data)))[::2] == (
        400,
        refused("invalid_experiment", ONE_MARKET),
    )
    assert post(app, headers, "export", spot(pack, json.dumps(data)))[0] == 200
    # A pack that lists no market as it should is refused for itself, whichever file comes with it.
    for broken in ({**_pack(), "markets": []}, {**_pack(), "markets": ["kraken"]}, {**_pack(), "markets": None}):
        as_csv = post(app, headers, "export", spot(broken, written(data)))[::2]
        assert as_csv == post(app, headers, "export", spot(broken, json.dumps(data)))[::2]
        assert as_csv == (400, refused("invalid_experiment", "Unsupported experiment pack."))


def test_size_and_rows_past_the_limits_are_refused_before_any_row_is_read(tmp_path, monkeypatch):
    app, headers = workstation(tmp_path)
    text = written(candles())
    monkeypatch.setattr(verifier, "_csv_amount", lambda *_args: pytest.fail("a row was read"))
    with monkeypatch.context() as patched:
        patched.setattr(manifest, "MAX_STEPS", len(candles()["candles"]) - 1)
        assert post(app, headers, "export", spot(_pack(), text))[::2] == (
            400,
            refused("invalid_experiment", "Invalid experiment data."),
        )
    with monkeypatch.context() as patched:
        patched.setitem(api._LIMITS, "data", len(text) - 1)
        patched.setattr(api, "csv_attachment", lambda *_args: pytest.fail("a CSV was read"))
        assert post(app, headers, "export", spot(_pack(), text))[::2] == (413, TOO_LARGE)


def test_a_csv_of_exactly_the_most_bars_v1_holds_is_read_in_full(tmp_path, monkeypatch):
    data = candles()
    monkeypatch.setattr(manifest, "MAX_STEPS", len(data["candles"]))
    text = written(data)

    assert csv_attachment(_pack(), text) == data == csv_attachment(_pack(), text.replace("\n", "\r\n"))
    app, headers = workstation(tmp_path)
    assert post(app, headers, "export", spot(_pack(), text))[0] == 200


def test_times_up_to_the_last_millisecond_v1_holds_are_read_as_whole_numbers():
    data = candles()
    shift = 253402300799999 - data["candles"][-1]["ts_ms"]
    data["candles"] = [{**row, "ts_ms": row["ts_ms"] + shift} for row in data["candles"]]

    assert csv_attachment(_pack(), written(data)) == data


def test_a_draft_made_at_another_timeframe_than_its_packs_takes_its_json_not_a_csv(tmp_path):
    # The pack is hourly. A CSV stands for candles at the pack's timeframe, so these four-hour bars differ from it.
    data = candles(timeframe="4h", spacing=4)
    producer, sender = workstation(tmp_path / "producer")
    receiver, headers = workstation(tmp_path / "receiver")
    made = post(producer, sender, "export", spot(_pack(), json.dumps(data)))[2]

    def check(attached):
        body = {"document": made["document"], "pack": json.dumps(_pack()), "data": attached}
        return post(receiver, headers, "verify", body)[::2]

    assert check(json.dumps(data))[1]["result"]["status"] == "verified"
    assert check(written(data)) == (400, refused("invalid_draft", "The original pack or data hash does not match."))
    assert post(producer, sender, "export", spot(_pack(), written(data)))[::2] == (
        400,
        refused("invalid_experiment", CANDLE),
    )


def test_holdout_locks_meet_a_csv_exactly_as_they_meet_its_json(tmp_path):
    data = candles()
    text = written(data)
    locked = tmp_path / "locked"
    lock(locked, 0)
    app, headers = workstation(locked)
    before = _files(locked)

    as_csv = post(app, headers, "export", spot(_pack(), text))[::2]

    assert as_csv == post(app, headers, "export", spot(_pack(), json.dumps(data)))[::2]
    assert as_csv[0] == 409 and _files(locked) == before
    producer, sender = workstation(tmp_path / "producer")
    made = post(producer, sender, "export", spot(_pack(), text))[2]
    lock(tmp_path / "receiver", 0)
    receiver, receiving = workstation(tmp_path / "receiver")
    verdicts = [
        post(receiver, receiving, "verify", {"document": made["document"], "pack": json.dumps(_pack()), "data": file})
        for file in (text, json.dumps(data))
    ]
    assert verdicts[0][::2] == verdicts[1][::2]
    assert verdicts[0][2]["result"]["reason"] == "holdout_overlap"


def test_the_future_read_diagnosis_reads_a_csv_as_it_reads_the_same_candles_in_json(tmp_path):
    data = candles()
    home, locked = tmp_path / "home", tmp_path / "locked"
    body = record(home, _pack(), data, starting_cash="10000", costs=options(False))
    attached = csv_attachment(_pack(), written(data))
    lock(locked, 0)

    checked = diagnose(home, body, attached)
    assert checked == diagnose(home, body, data) and checked["status"] == "checked"
    refusal = diagnose(locked, body, attached)
    assert refusal == diagnose(locked, body, data) and refusal["reason"] == "holdout_overlap"


def test_event_experiments_and_data_that_does_not_start_with_ts_ms_are_read_as_json_as_before(tmp_path):
    app, headers = workstation(tmp_path)
    text = written(candles())
    event_pack = json.dumps(exact()["pack"])
    for body in (
        {"source": "event", "pack": event_pack, "data": text},
        {"source": "event", "pack": json.dumps(_pack()), "data": text},
        spot(_pack(), text.replace("ts_ms", "time", 1)),
        spot(_pack(), "\n" + text),
        spot(exact()["pack"], text),
    ):
        assert post(app, headers, "export", body)[::2] == (400, INVALID_FILE), body
    made = post(app, headers, "export", {"source": "event", "pack": event_pack, "data": json.dumps(tape())})[2]
    attached = {"document": made["document"], "pack": event_pack, "data": text}
    assert post(app, headers, "verify", attached)[::2] == (400, INVALID_FILE)


def test_the_shipped_strategy_and_its_44_bar_research_file_make_a_draft_that_verifies(tmp_path):
    pack = (ROOT / "src/krellbot/packs/examples/starter-dual-ma-crossover.json").read_text(encoding="utf-8")
    text = (ROOT / "tests/fixtures/candles/kraken_SUIUSD_1h_ma_cross_synthetic.csv").read_bytes().decode("utf-8")
    producer, sender = workstation(tmp_path / "producer")
    receiver, headers = workstation(tmp_path / "receiver")

    status, _, made = post(producer, sender, "export", {"source": "spot", "pack": pack, "data": text, **SPOT})

    assert status == 200 and (made["draft"]["count"], made["draft"]["embedded"]) == (44, False)
    status, _, checked = post(receiver, headers, "verify", {"document": made["document"], "pack": pack, "data": text})
    assert (status, checked["result"]["status"]) == (200, "verified")
