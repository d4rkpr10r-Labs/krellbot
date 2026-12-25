"""Which text a strategy export or a revision download treats as private: a check for known shapes, not a guarantee.

Every case is saved as part of a revision (a string as its label, a field as a field of the pack) and then
downloaded, so each verdict is the one the export and the download give. REFUSED and EXPORTED hold what the rule
promises, with one label for each word that always makes a label private. KNOWN_MISSES and KNOWN_FALSE_REFUSALS are
examples, not complete lists, of what it still lets through and still refuses by mistake: ADR 1010 names their
classes. Every value is synthetic: no credential, path or note here belongs to anyone.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from krellbot.application import strategy_bundle
from krellbot.application.strategy import StrategyDraftService
from tests.test_strategy_bundle_round_trip import _fixture_pack

WALLET_KEY = "0x4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a3f362318"  # 0x and 64 hex digits
ETH_ADDRESS = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"  # 0x and 40 hex digits
SOL_MINT = "So11111111111111111111111111111111111111112"  # a token's public address on Solana
KEY = "demo0123456789abcdefgh"  # 22 letters and digits
KRAKEN_SECRET = base64.b64encode(b"demo" * 16).decode()  # shaped like a Kraken API secret: 64 bytes in base64

REFUSED_TEXT = [
    # Local paths.
    "Imported from /home/demo/pack.json",
    "Path：/home/a/b",
    "~/demo.json",
    "$HOME/demo/pack.json",
    "${HOME}/demo/pack.json",
    "%USERPROFILE%\\demo\\pack.json",
    "%APPDATA%/demo/pack.json",
    "C:\\Users\\demo",
    "[C:\\Users\\demo]",
    "path:C:\\x\\y",
    "file:C:/x/y",
    "file:///srv/packs/x.json",
    "\\\\demo-server\\packs",
    "//server/share/packs",
    "smb://nas.local/share/pack.json",
    "nfs://nas/demo",
    # Credentials in addresses and webhooks, and a key after "Bearer".
    "https://demo:pw@example.com/pack",
    "postgres://user:pw@db/x",
    "https://ghp_demo0123456789abcdefABCD@github.com/me/repo",
    "https://hooks.slack.com/services/T0/B0/demo",
    "https://discord.com/api/webhooks/123/demo",
    "https://discordapp.com/api/webhooks/123/demo",
    "https://api.telegram.org/bot123:demo/sendMessage",
    "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJkZW1vIn0.c2lnbmF0dXJl",
    "Authorization: Bearer sk_live_demo0123456789abcdef",
    "Bearer:demo0123456789abcdefgh",
    # A name that holds one of the listed words, whatever follows it: each word once, in order.
    "Password: demo",
    "passwd=demo",
    "My passphrase: correct horse battery",
    "API key: demo",
    "api_secret=demo",
    "apiToken: demo",
    "secret_key=demo",
    "Private key: demo",
    "client secret = demo",
    "access_token: demo",
    "AccessKey: demo",
    "auth token: demo",
    "refresh_token=demo",
    "bot_token: 1:demo",
    "Private notes: call the desk",
    "Seed phrase: abandon ability able",
    "recovery phrase: abandon ability able",
    "Secret phrase: abandon ability able",
    "mnemonic: abandon ability able",
    # The same words inside longer names, read as their letters, and each way a label may end.
    "KRAKEN_API_SECRET=demo",
    "x-api-key: demo",
    "--api-key=demo",
    "db_password=demo",
    "telegramBotToken: 1:demo",
    '"api_key": "demo"',
    "password：demo",
    # A name that ends in token, key or keys, its digits dropped, or holds secret or credential anywhere, before a
    # key-like value.
    f"token={KEY}",
    f"token := {KEY}",
    f"token2: {KEY}",
    "key: AKIAIOSFODNN7EXAMPLE",
    f"BINANCE_KEY={KEY}",
    f"keys: {KEY}",
    "Secret: kQH5HW8p1uGOVjbgWA7FunAmGO8lsSUX",
    f"secrets: {KEY}",
    f"SECRET_VALUE: {KRAKEN_SECRET}",
    f"kraken_secret_b64={KEY}",
    f"secret_id: {KEY}",
    f"secretValue: {KEY}",
    f"credential: {KEY}",
    f"Kraken credentials: {KEY}",
    f"credentials_json: {KEY}",
    "token: 123e4567-e89b-12d3-a456-426614174000",
    f"wallet_key: {WALLET_KEY}",
]

EXPORTED_TEXT = [
    # An ordinary value after a name that only ends in token, key, secret or credentials, or after "Bearer".
    "My secret: patience",
    "Top secret: RSI 30",
    "Secret: buy dips, sell rips",
    "Token = SOL",
    "token=PEPE when volume spikes",
    "quote_token=USDC",
    "Session key: London open",
    "Master key: patience",
    "key: support at 30k",
    "Kraken credentials: not stored here",
    "credentials: in the keyring",
    "secret_sauce: momentum",
    "Bearer market rally",
    "bearer bonds hedge",
    # A key-like value after a name that holds token or key but does not end in it.
    f"token_address: {SOL_MINT}",
    # Values that are not key-like: an Ethereum address, digits or letters alone, a short code, an address.
    f"token: {ETH_ADDRESS}",
    "token: 1000000000000000000000",
    "My secret: internationalization",
    "Token = BTCUSD2025Q1PERP",
    "Token: https://example.com/coins/a1b2c3d4e5f6a7b8c9d0e1f2",
    # Slashes between words or numbers, Reddit names, and "about" before a word.
    "see /r/algotrading/",
    "see /r/algotrading/ and /u/someone/",
    "SMA 10 / 30",
    "RSI 30/70",
    "BTC/USD momentum",
    "Mean reversion (ETH/USD, 1h/4h)",
    "DCA every Mon/Wed/Fri",
    "(a/b)/(c/d)",
    "Ratio =/ sizing/",
    "Note: /2 sizing",
    "Fees ~0.26%/side",
    "Size ~weekly/monthly rebalance",
    "Correlated ~ETH/BTC",
    # Web addresses, a user name without a password among them.
    "https://user@github.com/me/repo",
    "Idea from https://www.tradingview.com/script/abc-123/",
    "https://www.math.nyu.edu/~avellane/x.pdf",
    "https://example.com/~/x",
    "https://medium.com/@author/post-1",
    "http://127.0.0.1:8787/api/v1/tradingview",
    "https://example.com:8443/a/b",
    "x.com/a/b",
    # Dates, ratios and ordinary labels.
    "01/15/2024",
    "2024/01/15 10:00",
    "2026-03-02T00:00:00Z",
    "risk:reward 1:3",
    "ETH/BTC ratio 1:2",
    "x:y",
    "Plan A: buy / Plan B: wait",
    "Stop: 2% / Target: 6%",
    # Names and prose.
    "Jürgen Müller",
    "李小龙",
    "J. Doe <jdoe@example.com>",
    "The secret is patience",
    "Note: secret_key is not stored",
    "tokens: SOL, BONK",
    "Contraseña olvidada",
]

# Examples of what is still let through (ADR 1010): an ordinary-looking password after a bare label or "Bearer", a
# relative path, a key far from its label or with none, labels of more than two words before the colon, and labels
# the rule has no word for.
KNOWN_MISSES = [
    "secret: hunter2",
    "secret: correct horse battery staple",
    "token=abc",
    "github_token=abc",
    "Bearer:abc123",
    "Documents/trading/x.csv",
    "../private/file.csv",
    "/tmp",
    "C:notes.txt",
    "~alice/notes.txt",
    "Secret: my key is kQH5HW8p1uGOVjbgWA7FunAmGO8lsSUX",
    "AKIAIOSFODNN7EXAMPLE",
    f"API key (read only): {KEY}",
    f"API key 2: {KEY}",
    "pwd: hunter2",
    "Passwort: geheim123",
]

# Examples of what is still refused by mistake (ADR 1010): words between slashes read as a path, a letter, a colon
# and a slash read as a drive, a listed word before an ordinary value, a name that only contains a listed word, and a
# long address or code after a name that ends in token or key.
KNOWN_FALSE_REFUSALS = [
    "Plan B: /buy/ dips",
    "(/ETH/) rotation",
    "a:/b test",
    "Password: none needed",
    "Private key: none",
    "Robot token: SOL",
    "API keyword: momentum",
    f"Token: {SOL_MINT}",
    "Monkey: 1234567890abcdefghij",
]

REFUSED_FIELDS = [
    {"apiKey": "demo"},
    {"kraken_api_secret": "demo"},
    {"telegramBotToken": "1:demo"},
    {"db_password": "demo"},
    {"privateNotes": "demo"},
    {"seed_phrase": "abandon ability able"},
    {"password": 0.0},
    {"token": KEY},
    {"token": "rotation note " * 6 + KEY},
    {"secret": [KEY]},
    {"wallet_key": WALLET_KEY},
    {"kraken_secret_b64": KRAKEN_SECRET},
    {"credentials_json": KEY},
    {"/home/demo/x": 1},
    {"extra": [{"password": "demo"}]},
    {"extra": {"notes": "see C:\\demo\\x"}},
]

EXPORTED_FIELDS = [
    {"private": "x"},
    {"notes": "call desk"},
    {"token": "SOL"},
    {"token": ETH_ADDRESS},
    {"token": 0},
    {"password": None},
    {"password": False},
    {"api_key": ""},
    {"api_key": []},
    {"api_key": {"kept": "in the keyring"}},
    {"token_mint": SOL_MINT},
    {"token_id": "123"},
    {"quote_token": "USDC"},
    {"credentials": "see keyring"},
    {"params": {"token": 14}},
    {"secret_sauce": "momentum"},
    {"tokens": ["SOL"]},
]

# Examples of fields still let through: a credentials object, a key after the first 256 characters, and an
# ordinary-looking value or name.
KNOWN_FIELD_MISSES = [
    {"credentials": {"user": "u", "pass": "p"}},
    {"token": "rotation note " * 20 + KEY},
    {"github_token": "abc"},
    {"pwd": "hunter2"},
]

# Examples of fields still refused by mistake: a public key, and a name that only contains a listed word.
KNOWN_FIELD_FALSE_REFUSALS = [
    {"public_key": "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"},
    {"password_hint": "the usual"},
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


def test_each_word_that_always_makes_a_label_private_decides_a_refused_case(monkeypatch) -> None:
    words = strategy_bundle._ALWAYS_PRIVATE_WORDS
    undecided = []
    for word in words:
        monkeypatch.setattr(strategy_bundle, "_ALWAYS_PRIVATE_WORDS", tuple(other for other in words if other != word))
        if all(strategy_bundle._private_string(text) for text in REFUSED_TEXT):
            undecided.append(word)

    assert undecided == [], "no refused case needs these words"
