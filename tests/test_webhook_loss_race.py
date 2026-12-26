"""A signed freeze can lose its generation while queued behind a local loss check."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event

from krellbot.application import live_gate
from tests.test_operations_webhook import FREEZE, app_for, request


def test_loss_wins_after_signed_request_but_before_remote_write(tmp_path, monkeypatch):
    from krellbot.application import global_loss

    app = app_for(tmp_path)
    status = request(app)[1]
    assert status["generation"] == 0 and not status["frozen"]
    entered, resume = Event(), Event()
    lock = live_gate._freeze_lock

    @contextmanager
    def queued(home):
        entered.set()
        assert resume.wait(5)
        with lock(home):
            yield

    monkeypatch.setattr(live_gate, "_freeze_lock", queued)
    monkeypatch.setattr(global_loss, "enabled", lambda home: True)
    monkeypatch.setattr(global_loss, "refusal", lambda home: "paper_loss_breach")
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(request, app, FREEZE, state=status)
        try:
            assert entered.wait(5)
            live_gate.check_paper_loss(tmp_path)
            assert live_gate.freeze_state(tmp_path) == live_gate.FreezeState(1, True)
        finally:
            resume.set()
        assert result.result()[0] == 409
    assert live_gate.freeze_state(tmp_path) == live_gate.FreezeState(1, True)
    assert live_gate.kill_state(tmp_path).reason == "paper_loss_breach"
    assert request(app)[1]["generation"] == 1
