"""The 100,000-bar navigation check: 30 exact selections after the NS20 smoke pair, gated at p95 below 250 ms."""

import hashlib
import json
import os
import sys
from copy import deepcopy
from types import SimpleNamespace

import pytest

from bench import large_replay, navigation
from bench.navigation import report, validate
from bench.runner import ROOT

# Closes at bars 1,000, 4,300 ... 96,700 of the seeded CSV, read from the generator in
# frontend/e2e/fixtures.ts and written the way the detail panel shows them.
SEEDED_CLOSES = (
    "117.2058",
    "165.298",
    "186.7836",
    "183.5194",
    "175.3748",
    "166.7966",
    "111.1177",
    "77.2823",
    "74.2779",
    "65.3524",
    "73.291",
    "67.1928",
    "67.0473",
    "77.0632",
    "107.8796",
    "68.0871",
    "78.6597",
    "96.3284",
    "107.1187",
    "91.0705",
    "69.8421",
    "54.5548",
    "51.7232",
    "51.8346",
    "61.4404",
    "81.7108",
    "58.8403",
    "100.1879",
    "51.6845",
    "65.5748",
)


def smoke():
    return json.loads((ROOT / "bench/smoke.json").read_bytes())


def selections(timings=None):
    timings = timings or [(7 * n) % 30 + 1 for n in range(30)]
    return [
        {
            "index": index,
            "detail_ms": timings[n],
            "mounted": 37,
            "expected": SEEDED_CLOSES[n],
            "bar_ts": str(1_700_000_000_000 + 3_600_000 * index),
            "close": SEEDED_CLOSES[n],
        }
        for n, index in enumerate(range(1_000, 100_000, 3_300))
    ]


def test_p95_is_the_nearest_rank_of_the_raw_selections_and_every_row_carries_the_pair_evidence():
    source = smoke()
    # A permutation of 1..30 ms: the 29th smallest is 29, whatever the order.
    result = report(source, selections())
    assert result["workload"] == "ns20-warm-100k-navigation-v1" != source["workload"]
    assert result["p95_detail_ms"] == 29
    assert report(source, selections([10] * 28 + [400, 249]))["p95_detail_ms"] == 249
    assert [row["index"] for row in result["runs"]] == list(range(1_000, 100_000, 3_300))
    for row in result["runs"]:
        assert row["machine_sha256"] == source["machine_sha256"]
        for key in ("ordered_event_sha256", "final_ledger_sha256", "receipt_sha256", "fills_sha256"):
            assert row[key] == source["runs"][1][key]
    assert result["source"] == source and result["revision"] == source["revision"]


def edited(change):
    rows = selections()
    change(rows)
    return rows


@pytest.mark.parametrize(
    "rows",
    [
        selections()[:-1],
        selections() + selections()[-1:],
        edited(lambda rows: rows.insert(1, rows.pop(2))),
        edited(lambda rows: rows.__setitem__(5, rows[4])),
        edited(lambda rows: rows[1].update(bar_ts="1700000000000")),
        edited(lambda rows: rows[1].update(index=3)),
        edited(lambda rows: rows[1].update(close="999", expected="999")),
        edited(lambda rows: rows[1].update(close="65.726")),
        edited(lambda rows: rows[1].update(mounted=500)),
        edited(lambda rows: rows[1].update(detail_ms=-1)),
        edited(lambda rows: rows[1].update(detail_ms=12.5)),
        edited(lambda rows: rows[1].update(detail_ms=True)),
        edited(lambda rows: rows[1].update(retried=True)),
        edited(lambda rows: rows[1].pop("mounted")),
    ],
)
def test_refuses_truncated_reordered_repeated_or_edited_selections(rows):
    with pytest.raises(ValueError):
        report(smoke(), rows)


@pytest.mark.parametrize(
    "change",
    [
        lambda source: source["runs"].pop(),
        lambda source: source["runs"][1].update(fills_sha256="0" * 64),
        # Both runs agree with each other, but not with the recorded control.
        lambda source: [run.update(fills_sha256="0" * 64) for run in source["runs"]],
        lambda source: source["runs"][0].update(detail_close="69.6490"),
        lambda source: source["summary"]["warm"].update(median_ms=1),
        lambda source: source["machine"].update(cpus=64),
        lambda source: source.update(workload="ns20-warm-100k-navigation-v1"),
    ],
)
def test_refuses_a_smoke_pair_that_is_incomplete_or_differs_from_the_recorded_control(change):
    source = smoke()
    change(source)
    with pytest.raises(ValueError):
        report(source, selections())


@pytest.mark.parametrize(
    "change",
    [
        lambda doc: doc.update(p95_detail_ms=28),
        lambda doc: doc["runs"].pop(),
        lambda doc: doc["runs"].reverse(),
        lambda doc: doc["runs"][3].update(close="51.6845"),
        lambda doc: doc["runs"][3].update(receipt_sha256="0" * 64),
        lambda doc: doc["runs"][3].update(note="edited"),
        lambda doc: doc["source"]["runs"][1].update(detail_ms=1),
        lambda doc: doc.update(revision="0" * 40),
        lambda doc: doc.pop("source"),
    ],
)
def test_a_saved_report_is_rebuilt_from_its_own_selections_and_refused_when_they_disagree(change):
    saved = json.loads(json.dumps(report(smoke(), selections())))
    assert validate(deepcopy(saved)) == 29
    change(saved)
    with pytest.raises(ValueError):
        validate(saved)


def fake_git(status=b""):
    """Git's answers for a checkout of the smoke pair's commit, with `status` as what differs from it."""
    answers = {
        ("rev-parse", "HEAD"): smoke()["revision"].encode() + b"\n",
        ("rev-parse", "--show-toplevel"): os.fsencode(ROOT) + b"\n",
        ("status", "--porcelain", "--untracked-files=all"): status,
        ("ls-files", "-v", "-z"): b"H bench/navigation.py\0",
    }
    return lambda *args: answers[args]


def run_command(monkeypatch, tmp_path, rows, output=None, git=None, started=None):
    """Exercise the real command with Git and the browser run replaced by their answers and two raw files."""
    output = output or tmp_path / "navigation.json"

    def run(cmd, *, check, cwd, env):
        if started is not None:
            started.append(cmd)
        assert check and cmd[1:] == ["-m", "bench.runner", cmd[3], "--smoke"]
        with open(cmd[3], "x", encoding="utf-8") as stream:
            json.dump(smoke(), stream)
        with open(env["KRELLBOT_HISTORY_PROBES"], "x", encoding="utf-8") as stream:
            stream.write(rows)

    monkeypatch.setattr(sys, "argv", ["bench.navigation", str(output)])
    monkeypatch.setattr(large_replay, "git", git or fake_git())
    monkeypatch.setattr(navigation, "subprocess", SimpleNamespace(run=run))
    navigation.main()


def lines(timings=None):
    return "".join(json.dumps(row) + "\n" for row in selections(timings))


def test_command_writes_one_new_report_with_its_evidence_line_and_fails_at_250_ms(tmp_path, monkeypatch, capsys):
    run_command(monkeypatch, tmp_path, lines([10] * 28 + [249, 400]), tmp_path / "pass.json")
    printed = capsys.readouterr().out.splitlines()
    saved = (tmp_path / "pass.json").read_bytes()
    assert validate(json.loads(saved)) == 249
    evidence = json.loads(printed[-2].removeprefix("[bench-evidence] "))
    assert evidence["workload"] == "ns20-warm-100k-navigation-v1" and evidence["count"] == 30
    assert evidence["artifact_sha256"] == hashlib.sha256(saved).hexdigest()
    assert json.loads(printed[-1]) == {"p95_detail_ms": 249, "limit_ms": 250}

    with pytest.raises(SystemExit, match="250 ms is not below 250 ms"):
        run_command(monkeypatch, tmp_path, lines([10] * 28 + [250, 251]), tmp_path / "fail.json")
    # A missed target keeps its result.
    assert validate(json.loads((tmp_path / "fail.json").read_bytes())) == 250

    with pytest.raises(SystemExit):
        run_command(monkeypatch, tmp_path, lines(), tmp_path / "pass.json")
    assert (tmp_path / "pass.json").read_bytes() == saved


@pytest.mark.parametrize("status", [b" M bench/navigation.py\n", b"?? navigation-report.json\n"])
def test_command_refuses_a_checkout_that_differs_from_its_commit_before_the_browser_starts(
    tmp_path, monkeypatch, capsys, status
):
    started = []
    with pytest.raises(SystemExit):
        run_command(monkeypatch, tmp_path, lines(), git=fake_git(status), started=started)
    assert "clean Git checkout" in capsys.readouterr().err
    assert started == [] and not (tmp_path / "navigation.json").exists()


@pytest.mark.parametrize("rows", [lines()[:-20], "", lines().replace("\n", "\n\n", 1)])
def test_command_writes_nothing_from_a_cut_short_or_damaged_selection_file(tmp_path, monkeypatch, rows):
    with pytest.raises(ValueError):
        run_command(monkeypatch, tmp_path, rows)
    assert not (tmp_path / "navigation.json").exists()


def test_the_browser_selects_the_checked_bars_only_when_asked_and_only_after_the_warm_record():
    spec = (ROOT / "frontend/e2e/ns20-100k-rows.spec.ts").read_text(encoding="utf-8")
    warm = spec.index('await inspect(page, guard, "warm"')
    gate = spec.index("const probes = process.env.KRELLBOT_HISTORY_PROBES;")
    assert spec.rindex("if (bench) {", 0, warm) < warm < gate < spec.index("async function inspect(")
    assert "for (let index = 1000; index < 100000; index += 3300) {" in spec[gate:]
    assert navigation.INDICES == tuple(range(1000, 100000, 3300))
    row = spec[spec.index("appendFileSync(probes, JSON.stringify({", gate) : spec.index("}) + ", gate)]
    assert all(key in row for key in navigation.FIELDS)
