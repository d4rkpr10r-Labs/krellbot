"""A well-formed paper arm refused for lack of unreserved cash is a state refusal."""

from test_ns14_reservations import _write_pack

from krellbot import cli, config


def test_paper_arm_distinguishes_over_reservation_from_bad_input(home, capsys):
    first = _write_pack(home, pack_id="first-paper", cap_pct=100, pair="SUIUSD")
    second = _write_pack(home, pack_id="second-paper", cap_pct=100, pair="XLMUSD")
    options = ["--venue", "kraken", "--mode", "paper", "--paper-balance"]
    assert cli.cmd_arm([str(first), *options, "1000"]) == 0
    capsys.readouterr()
    saved = config.config_path(home).read_bytes()

    assert cli.cmd_arm([str(second), *options, "1000"]) == 1
    assert capsys.readouterr().out.strip() == "combined paper reservation would exceed account cash"
    assert config.config_path(home).read_bytes() == saved

    assert cli.cmd_arm([str(second), *options, "invalid"]) == 2
    assert "invalid --paper-balance" in capsys.readouterr().err
    assert config.config_path(home).read_bytes() == saved
