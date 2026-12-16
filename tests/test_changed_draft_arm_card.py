"""A changed local draft may still produce a card, but can never become an arm."""

import hashlib
import json

import pytest

from krellbot.agent.actors import KRELL
from krellbot.agent.confirm import CODE_CONFIRM_MISMATCH, CODE_CONFIRM_UNKNOWN
from krellbot.application.paper import CODE_INVALID_PACK
from krellbot.application.strategy import StrategyDraftService
from tests.test_krell_arm_card_risk import CURSOR, _arm, _armed, _asked, _core, _pack, _validated

pytestmark = pytest.mark.usefixtures("fresh_keyring")


@pytest.mark.parametrize("before", [True, False])
def test_even_valid_replacement_bytes_cannot_run_under_the_previous_revision(home, before):
    revision = _validated(home, _pack())
    path = StrategyDraftService(home).revision_path(revision)
    changed = json.dumps(_pack(max_account_pct=3), sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(changed).hexdigest()
    assert digest != revision
    params = _arm(revision, daily_loss_limit_pct="5")
    core = _core(home)
    if before:
        path.write_bytes(changed)
    card = _asked(core, params)
    if before:
        assert card["strategy_risk"] is None and card["confirm"]["pack_sha256"] == digest
    else:
        path.write_bytes(changed)
    token = card["confirm"]["ticket_id"]
    result = core.call(KRELL, "paper_arm", params, confirm_token=token)
    assert result["ok"] is False and result["code"] == (CODE_INVALID_PACK if before else CODE_CONFIRM_MISMATCH)
    assert core.call(KRELL, "paper_arm", params, confirm_token=token)["code"] == CODE_CONFIRM_UNKNOWN
    denied = core.call(CURSOR, "paper_arm", params)
    assert denied["ok"] is False and "confirm" not in denied
    assert not (home / "agent-packs" / (digest + ".json")).exists()
    assert not _armed(home)
