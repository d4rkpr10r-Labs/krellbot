"""Which text a strategy export or a revision download treats as private: a check for known shapes, not a guarantee.

Every case is saved as part of a revision (a string as its label, a field as a field of the pack) and then
downloaded, so each verdict is the one the export and the download give. REFUSED and EXPORTED are what the rule must
do, and they hold the shapes an independent review tried. KNOWN_MISSES and KNOWN_FALSE_REFUSALS are the shapes ADR
1010 lists as still let through or still refused: they are pinned here so that a change to the rule shows up, and the
ADR is brought up to date with it. Every value is synthetic: no credential, path or note here belongs to anyone.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from krellbot.application import strategy_bundle
from krellbot.application.strategy import StrategyDraftService
from tests.test_strategy_bundle_round_trip import _fixture_pack

REFUSED_TEXT = [
    # Local paths.
    "Imported from /home/demo/pack.json",
    "|/home/a/b",
    "->/home/a/b",
    "Path：/home/a/b",
    "~/demo.json",
    "~alice/notes.txt",
    "C:\\Users\\demo",
    "[C:\\Users\\me]",
    "{C:\\x}",
    "path:C:\\x\\y",
    "file:C:/x/y",
    "file:///C:/demo/pack.json",
    "file:///srv/packs/x.json",
    "\\\\demo-server\\packs",
    "\\\\?\\C:\\demo",
    "//server/share/packs",
    "smb://nas.local/share/pack.json",
    "nfs://nas/demo",
    # Credentials in addresses and webhooks.
    "https://demo:pw@example.com/pack",
    "ftp://user:pw@host/x",
    "wss://user:pw@host/x",
    "postgres://user:pw@db/x",
    "https://ghp_demo0123456789abcdefABCD@github.com/me/repo",
    "https://hooks.slack.com/services/T0/B0/demo",
    "https://discord.com/api/webhooks/123/demo",
    "https://discordapp.com/api/webhooks/123/demo",
    "https://api.telegram.org/bot123:demo/sendMessage",
    # A label named plainly for a credential or private notes, whatever follows it.
    "secret_key=abc",
    "client_secret=abc",
    "api_secret=abc",
    "refresh_token=abc",
    "github_token=abc",
    "db_password=abc",
    "KRAKEN_API_SECRET=demo",
    "apikey=demo",
    "APIKEY: demo",
    "auth token: abc",
    "API key: demo",
    "apiKey: demo",
    "x-api-key: demo",
    "--api-key=demo",
    "client secret = demo",
    "bot token: 1:demo",
    "Password: hunter2",
    "passwd=demo",
    "My passphrase: correct horse battery",
    "Private notes: call the desk",
    "private_notes=demo",
    # A bare label or "Bearer" followed by a key-like value.
    "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJkZW1vIn0.c2lnbmF0dXJl",
    "Authorization: Bearer sk_live_demo0123456789abcdef",
    "Bearer:demo0123456789abcdefgh",
    "token=demo0123456789abcdefgh",
    "Secret: kQH5HW8p1uGOVjbgWA7FunAmGO8lsSUX",
    "key: AKIAIOSFODNN7EXAMPLE",
    "token: 123e4567-e89b-12d3-a456-426614174000",
]

EXPORTED_TEXT = [
    # Ordinary words after a bare credential word, and a Reddit name.
    "My secret: patience",
    "Top secret: RSI 30",
    "Token = SOL",
    "Bearer market rally",
    "see /r/algotrading/",
    "see /r/algotrading/ for ideas",
    "token=PEPE when volume spikes",
    "bearer bonds hedge",
    "https://user@github.com/me/repo",
    "Secret: buy dips, sell rips",
    "Ratio =/ sizing/",
    "Token: SOL desk",
    "quote_token=USDC",
    "base token: SOL",
    "token: 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
    "token: 1000000000000000000000",
    "Token = BTCUSD2025Q1",
    "My secret: internationalization",
    "Token: https://example.com/coins/a1b2c3d4e5f6a7b8c9d0e1f2",
    "Secret: momentum/mean-reversion/2024",
    "Secret: RSI-14-crossover-strategy-v2",
    "Secret sauce: momentum",
    "Note: secret_key is not stored",
    "key: support at 30k",
    "credentials: in the keyring",
    "tokens: SOL, BONK",
    "public_key: abc",
    "SMA token=demo",
    "see /r/algotrading/ and /u/someone/",
    # Ordinary labels, notes and addresses.
    "SMA 10 / 30",
    "RSI 30/70",
    "BTC/USD momentum",
    "ETH/BTC ratio 1:2",
    "50/50 DCA",
    "1/2 Kelly",
    "TP 2R / SL 1R",
    "Mean reversion (ETH/USD, 1h/4h)",
    "w/ RSI filter",
    "4h/1d/1w confluence",
    "DCA every Mon/Wed/Fri",
    "Idea from https://www.tradingview.com/script/abc-123/",
    "see https://x.com/@trader/status/1",
    "https://medium.com/@author/post-1",
    "http://127.0.0.1:8787/api/v1/tradingview",
    "https://example.com:8443/a/b",
    "2024-01-15",
    "01/15/2024",
    "2024/01/15 10:00",
    "Q1/2024",
    "risk:reward 1:3",
    "R:R = 1:2",
    "Jürgen Müller",
    "O'Brien",
    "李小龙",
    "J. Doe <jdoe@example.com>",
    "secret sauce",
    "The secret is patience",
    "Sell 1/3 at TP1, 1/3 at TP2",
    "2026-03-02T00:00:00Z",
    "Mon, 02 Mar 2026 10:00:00 GMT",
    "token rotation (SOL→JUP)",
    "Stop: 2% / Target: 6%",
    "Exit: trailing 3%",
    "x:y",
    "a: b",
    "Plan A: buy / Plan B: wait",
    "Buy when price > SMA(20) / SMA(50)",
    "Fees ~0.26%/side",
    "size = 1/10 of cash",
    "Kraken (spot) / Coinbase (spot)",
    "BTC/USD;ETH/USD",
    "pairs: BTC/USD, ETH/USD",
    "ratio=(fast/slow)",
    "Note: /2 sizing",
    "Mise à jour: 12/03",
    "Contraseña olvidada",
    "パスワードなし",
    "Prix (€/BTC)",
    "price/volume",
    "(https://example.com/a/b)",
    "Webhook: http://127.0.0.1:8787/api/v1/tradingview/alert",
    "(a/b)/(c/d)",
    "x.com/a/b",
]

# Still let through (ADR 1010): a short value after a bare label or "Bearer", a path of one part or with no slash
# after its drive, a key with no label, and labels the rule has no word for.
KNOWN_MISSES = [
    "Bearer:abc123",
    "token := abc",
    "token=abc",
    "secret: hunter2",
    "/tmp",
    "C:notes.txt",
    "AKIAIOSFODNN7EXAMPLE",
    "pwd: hunter2",
    "pin=1234",
]

# Still refused (ADR 1010): words between slashes read as a path, a letter, a colon and a slash read as a drive, a
# password label wins over any value, a home path is refused even without a name in it, and a long address after a
# bare label reads as a key.
KNOWN_FALSE_REFUSALS = [
    "Plan B: /buy/ dips",
    "(/ETH/) rotation",
    "a:/b test",
    "Sizing: x:/y",
    "Password: none needed",
    "log at ~/krell.log",
    "Token: So11111111111111111111111111111111111111112",
    "secret_sauce: momentum",
]

REFUSED_FIELDS = [
    {"api_key": "demo"},
    {"apiKey": "demo"},
    {"API_KEY": "demo"},
    {"kraken_api_key": "demo"},
    {"kraken_api_secret": "demo"},
    {"api_secret": "demo"},
    {"secret_key": "demo"},
    {"client_secret": "demo"},
    {"telegram_bot_token": "1:demo"},
    {"bot_token": "1:demo"},
    {"refresh_token": "demo"},
    {"db_password": "demo"},
    {"privateNotes": "demo"},
    {"my_private_notes": "demo"},
    {"password": 0.0},
    {"access token": "demo"},
    {"auth_token": "demo"},
    {"Auth-Token": "demo"},
    {"passphrase": "demo"},
    {"clientsecret": "demo"},
    {"accesstoken": "demo"},
    {"token": "demo0123456789abcdefgh"},
    {"secret": ["demo0123456789abcdefgh"]},
    {"/home/demo/x": 1},
    {"extra": [{"password": "demo"}]},
    {"extra": {"notes": "see C:\\demo\\x"}},
]

EXPORTED_FIELDS = [
    {"private": "x"},
    {"notes": "call desk"},
    {"token": "SOL"},
    {"token": 0},
    {"token": False},
    {"token": {}},
    {"token": []},
    {"token": [""]},
    {"secret": None},
    {"secret": ""},
    {"api_key": ""},
    {"password": None},
    {"token_id": "123"},
    {"credentials": "see keyring"},
    {"params": {"token": 14}},
    {"thresholds": {"secret": 0.5}},
    {"sort_key": "x"},
    {"public_key": "abc"},
    {"tokens": ["SOL"]},
    {"indicators_extra": {"secret_sauce": {"kind": "sma", "period": 10}}},
    {"api_key": {"kept": "in the keyring"}},
]

# Still let through (ADR 1010): a credentials object, and a field named only key.
KNOWN_FIELD_MISSES = [
    {"credentials": {"user": "u", "pass": "p"}},
    {"key": "abc"},
]

# Still refused (ADR 1010): a field whose joined name holds secret.
KNOWN_FIELD_FALSE_REFUSALS = [
    {"secret_sauce": "momentum"},
]


def _refused(home: Path, packs: list[dict]) -> list[bool]:
    """For each pack, saved as a revision, whether its download is refused for private text."""

    store = StrategyDraftService(home)
    verdicts = []
    for pack in packs:
        revision_id = store.create(pack)["revision_id"]
        try:
            strategy_bundle.revision_download(home, revision_id)
        except strategy_bundle.BundleRefused as refused:
            assert refused.code == "revision_holds_private_text", refused.code
            verdicts.append(True)
        else:
            verdicts.append(False)
    return verdicts


def _labelled(texts: list[str]) -> list[dict]:
    return [{**_fixture_pack(), "label": text} for text in texts]


def _with_fields(cases: list[dict]) -> list[dict]:
    return [{**_fixture_pack(), **case} for case in cases]


@pytest.mark.parametrize(
    "build, cases, refused",
    [
        pytest.param(_labelled, REFUSED_TEXT, True, id="refused text"),
        pytest.param(_labelled, EXPORTED_TEXT, False, id="exported text"),
        pytest.param(_labelled, KNOWN_MISSES, False, id="known misses"),
        pytest.param(_labelled, KNOWN_FALSE_REFUSALS, True, id="known false refusals"),
        pytest.param(_with_fields, REFUSED_FIELDS, True, id="refused fields"),
        pytest.param(_with_fields, EXPORTED_FIELDS, False, id="exported fields"),
        pytest.param(_with_fields, KNOWN_FIELD_MISSES, False, id="known field misses"),
        pytest.param(_with_fields, KNOWN_FIELD_FALSE_REFUSALS, True, id="known field false refusals"),
    ],
)
def test_each_known_shape_gets_its_documented_verdict(home: Path, build, cases: list, refused: bool) -> None:
    verdicts = _refused(home, build(cases))

    wrong = [case for case, verdict in zip(cases, verdicts, strict=True) if verdict is not refused]
    assert wrong == [], f"these cases were not given refused={refused}"
