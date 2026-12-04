"""The first save in Settings → Agents & limits never turns live on (D17).

The editor reads the policy (``GET /api/v1/user-policy``) and sends it back
with the person's edits and the read's ``digest`` as ``expected_digest``.
Live and key export are not editable there, so it sends them back exactly as
the engine reported them. On a home with no ``user-policy.json`` that report
is the no-file default, ``allow_live: true``. The save must write only what
the person changed, so the file gets no explicit ``"allow_live": true``.

A flag the person did change, or one the file already sets, is written as
before, and a save without a digest still writes every flag.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from krellbot.application import user_policy
from krellbot.release_policy import PAPER_ONLY_RELEASE
from tests.test_user_policy_stale_save_api import _client, _file, _hand_edit, _journal_rows

FLAGS = ("allow_paper_arm", "allow_live", "allow_key_export")


def _editor_save(call, read: dict, *, allow_paper_arm: bool | None = None, **agents: object) -> tuple[int, dict]:
    """What AgentsSection sends: the read policy with the person's edits, and the read's digest."""
    policy = json.loads(json.dumps(read["policy"]))
    if allow_paper_arm is not None:
        policy["allow_paper_arm"] = allow_paper_arm
    policy["agents"].update(agents)
    return call("PUT", {"policy": policy, "expected_digest": read["digest"]})


def _on_disk(home: Path) -> dict:
    return json.loads(_file(home).read_bytes())


def test_the_first_save_on_a_home_with_no_policy_file_writes_no_allow_live(home: Path):
    assert PAPER_ONLY_RELEASE is True
    call = _client(home)
    _status, read = call("GET")
    assert read["digest"] == user_policy.DIGEST_ABSENT
    assert read["policy"]["allow_live"] is True

    status, body = _editor_save(call, read, max_paper_balance="5000")

    assert status == 200, body
    assert body["code"] == user_policy.CODE_POLICY_UPDATED
    on_disk = _on_disk(home)
    assert "allow_live" not in on_disk
    assert on_disk["agents"]["max_paper_balance"] == "5000"
    assert on_disk["schema_version"] == "2"


def test_the_first_save_writes_only_the_fields_the_person_changed(home: Path):
    call = _client(home)
    _status, read = call("GET")

    _editor_save(call, read, max_agent_arms=1)

    # The flags came back as the defaults the read showed, so none is written;
    # the agent limits, which the person edited, are.
    assert set(_on_disk(home)) == {"schema_version", "agents"}
    assert _on_disk(home)["agents"]["max_agent_arms"] == 1


def test_after_the_first_save_live_reads_and_checks_exactly_as_with_no_file(home: Path):
    call = _client(home)
    _status, before = call("GET")
    check_before = user_policy.check(home, user_policy.ACTION_LIVE)

    _editor_save(call, before, max_paper_balance="5000")

    _status, after = call("GET")
    assert after["code"] == user_policy.CODE_OK
    assert after["policy"]["allow_live"] is before["policy"]["allow_live"]
    assert after["policy"]["allow_key_export"] is before["policy"]["allow_key_export"]
    assert after["policy"]["allow_paper_arm"] is before["policy"]["allow_paper_arm"]
    assert after["policy"]["agents"]["max_paper_balance"] == "5000"
    check_after = user_policy.check(home, user_policy.ACTION_LIVE)
    assert (check_after.ok, check_after.code, check_after.message) == (
        check_before.ok,
        check_before.code,
        check_before.message,
    )
    loaded = user_policy.load_policy(home)
    assert loaded.allow_live == user_policy.DEFAULT_POLICY.allow_live
    assert loaded.agents.max_paper_balance == Decimal(5000)


def test_later_saves_from_the_editor_keep_allow_live_unset(home: Path):
    call = _client(home)
    _status, read = call("GET")
    _status, first = _editor_save(call, read, max_paper_balance="5000")

    _status, again = call("GET")
    assert again["digest"] == first["digest"]
    status, second = _editor_save(call, again, max_paper_balance="4000")

    assert status == 200, second
    assert "allow_live" not in _on_disk(home)
    assert _on_disk(home)["agents"]["max_paper_balance"] == "4000"


def test_a_flag_the_person_changes_is_written(home: Path):
    call = _client(home)
    _status, read = call("GET")

    _editor_save(call, read, allow_paper_arm=False)

    on_disk = _on_disk(home)
    assert on_disk["allow_paper_arm"] is False
    assert "allow_live" not in on_disk
    assert user_policy.check(home, user_policy.ACTION_PAPER_ARM).ok is False

    # Turning it back on is a change too, and the file now sets the flag.
    _status, read = call("GET")
    _editor_save(call, read, allow_paper_arm=True)
    assert _on_disk(home)["allow_paper_arm"] is True


def test_a_save_that_turns_live_off_writes_it_and_it_is_enforced(home: Path):
    call = _client(home)
    _status, read = call("GET")
    policy = dict(read["policy"], allow_live=False)

    status, body = call("PUT", {"policy": policy, "expected_digest": read["digest"]})

    assert status == 200, body
    assert _on_disk(home)["allow_live"] is False
    assert user_policy.check(home, user_policy.ACTION_LIVE).code == user_policy.CODE_POLICY_DENIED


def test_a_file_that_turns_live_off_keeps_it_off_through_an_editor_save(home: Path):
    call = _client(home)
    _hand_edit(home, {**user_policy.DEFAULT_POLICY.to_dict(), "allow_live": False})
    _status, read = call("GET")
    assert read["policy"]["allow_live"] is False

    _editor_save(call, read, max_paper_balance="5000")

    assert _on_disk(home)["allow_live"] is False
    assert user_policy.check(home, user_policy.ACTION_LIVE).code == user_policy.CODE_POLICY_DENIED


def test_a_file_that_sets_live_on_keeps_its_explicit_value(home: Path):
    call = _client(home)
    _hand_edit(home, user_policy.DEFAULT_POLICY.to_dict())
    _status, read = call("GET")

    _editor_save(call, read, max_paper_balance="5000")

    # The person set it in the file, so it stays set; only an unset flag stays unset.
    assert _on_disk(home)["allow_live"] is True


def test_a_save_without_a_digest_still_writes_every_flag(home: Path):
    call = _client(home)
    payload = user_policy.DEFAULT_POLICY.to_dict()

    status, body = call("PUT", {"policy": payload})

    assert status == 200, body
    assert _on_disk(home) == payload


def test_saving_over_an_invalid_file_writes_every_flag(home: Path):
    call = _client(home)
    _file(home).write_bytes(b"{not json")
    _status, read = call("GET")
    assert read["code"] == user_policy.CODE_POLICY_INVALID

    # The editor's reset sends live back as the engine enforces it: off.
    reset = {"schema_version": "1", "allow_paper_arm": True, "allow_live": False, "allow_key_export": False}
    status, body = call("PUT", {"policy": reset, "expected_digest": read["digest"]})

    assert status == 200, body
    assert {flag: _on_disk(home)[flag] for flag in FLAGS} == {
        "allow_paper_arm": True,
        "allow_live": False,
        "allow_key_export": False,
    }


def test_a_v2_file_that_leaves_flags_unset_reads_them_as_the_defaults(home: Path):
    agents = user_policy.DEFAULT_AGENT_LIMITS.to_dict()
    _hand_edit(home, {"schema_version": "2", "agents": agents})

    read = user_policy.read_policy(home)

    assert read.invalid is False
    assert read.policy == user_policy.DEFAULT_POLICY
    for action in user_policy.ACTIONS:
        assert user_policy.check(home, action).ok is user_policy.DEFAULT_POLICY.allows(action)


def test_a_v2_file_that_sets_one_flag_keeps_it_and_defaults_the_rest(home: Path):
    agents = user_policy.DEFAULT_AGENT_LIMITS.to_dict()
    _hand_edit(home, {"schema_version": "2", "allow_live": False, "agents": agents})

    policy = user_policy.load_policy(home)

    assert policy.allow_live is False
    assert policy.allow_paper_arm is user_policy.DEFAULT_POLICY.allow_paper_arm
    assert policy.allow_key_export is user_policy.DEFAULT_POLICY.allow_key_export


def test_a_v2_file_still_fails_closed_without_agents_with_an_unknown_key_or_a_bad_flag(home: Path):
    agents = user_policy.DEFAULT_AGENT_LIMITS.to_dict()
    for payload in (
        {"schema_version": "2"},
        {"schema_version": "2", "allow_live": True},
        {"schema_version": "2", "agents": agents, "allow_agent_close": True},
        {"schema_version": "2", "agents": agents, "allow_live": "true"},
        {"schema_version": "2", "agents": agents, "allow_live": None},
        {"schema_version": "1", "allow_paper_arm": True, "allow_key_export": False},
    ):
        _hand_edit(home, payload)
        read = user_policy.read_policy(home)
        assert read.invalid is True, payload
        assert read.policy.allow_live is False, payload
        assert user_policy.check(home, user_policy.ACTION_LIVE).code == user_policy.CODE_POLICY_INVALID


def test_a_save_payload_must_still_carry_every_flag(home: Path):
    call = _client(home)
    _status, read = call("GET")
    payload = {key: value for key, value in read["policy"].items() if key != "allow_live"}

    status, body = call("PUT", {"policy": payload, "expected_digest": read["digest"]})

    assert status == 400
    assert body["code"] == user_policy.CODE_BAD_INPUT
    assert not _file(home).exists()


def test_the_first_save_is_audited_with_the_policy_it_enforces(home: Path):
    call = _client(home)
    _status, read = call("GET")

    _editor_save(call, read, max_paper_balance="5000")

    rows = [json.loads(line) for line in _journal_rows(home)]
    changed = [r["detail"] for r in rows if r.get("kind") == "user_policy" and r["detail"].get("event") == "changed"]
    assert len(changed) == 1
    assert changed[0]["before"]["allow_live"] is True
    assert changed[0]["after"]["allow_live"] is True
    assert changed[0]["after"]["agents"]["max_paper_balance"] == "5000"


def test_saving_the_same_edit_twice_writes_once(home: Path):
    call = _client(home)
    _status, read = call("GET")
    _editor_save(call, read, max_paper_balance="5000")
    written = _file(home).read_bytes()

    _status, again = call("GET")
    status, second = _editor_save(call, again, max_paper_balance="5000")

    assert status == 200, second
    assert second["code"] == user_policy.CODE_OK
    assert _file(home).read_bytes() == written
