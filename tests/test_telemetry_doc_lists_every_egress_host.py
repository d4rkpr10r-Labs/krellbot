"""`docs/telemetry.md` lists every host Krellbot's code can contact, and no other.

The hosts are read from the code, never from a second list kept here:

- the scheduled tick's candle hosts (``scheduled_venues.PUBLIC_CANDLE_HOSTS``);
- the instrument-rules client, run for every venue a paper run can arm
  (``secrets.VENUES``) against a transport that records each URL it is given;
- Krell's candle loader, run for every venue it offers (``LOAD_VENUES``) while
  urllib records each request and opens nothing;
- the base URL of every venue adapter the ``krellbot.venues`` package exports;
- the prediction-market allowlist, the AI provider presets and sign-in
  endpoints, the krellbot.dev endpoints, the community pack index and the
  command line's own hosts.

A guard then reads every ``http(s)://`` address written in ``src/krellbot``
and fails on a host that none of those sources names, so a new host cannot
arrive without this file learning where it comes from.

The doc's hosts are the backticked names in every table column whose header
says "host". Nothing here opens a socket: urllib's opener records and refuses
each request, and the socket layer refuses too.

The backup telemetry event is checked here as well: its keys are the ones the
doc lists, and it carries no local path.
"""

from __future__ import annotations

import ast
import contextlib
import json
import re
import socket
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

import pytest

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "telemetry.md"
SOURCE = REPO / "src" / "krellbot"

_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
# Addresses written in the code that no code path requests. Each is named
# with the reason it is never contacted; everything else must be reachable.
_NAMED_BUT_NEVER_CONTACTED = {
    "docs.kalshi.com": "fee-model sources cited as text in predictions/fees.py",
    "kalshi.com": "a fee-model source cited as text in predictions/fees.py",
    "www.apple.com": "the DOCTYPE of the launchd plist that service/render.py writes",
    "schemas.microsoft.com": "the XML namespace of the Task Scheduler file that service/render.py writes",
}
_HOSTNAME = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+")
_URL = re.compile(r"https?://[^\s'\"<>()]+")


class _Refused(OSError):
    """Raised in place of every request, so nothing leaves the test."""


def _host(value: str) -> str:
    host = urlsplit(value).hostname if "://" in value else value
    assert host, f"no host in {value!r}"
    return host.lower()


def _no_socket(*_args, **_kwargs):
    raise _Refused("test: no sockets")


class _RecordingGet:
    """A public-data transport that records each URL and answers with nothing."""

    def __init__(self) -> None:
        self.urls: list[str] = []

    def get(self, url: str, headers: dict | None = None) -> dict:
        self.urls.append(url)
        return {}


def _pairs_to_try(venue: str) -> tuple[str, ...]:
    from krellbot.data.instruments import native_pair
    from krellbot.data.spot_public import supported_spot_pairs

    spelled = (native_pair(venue, human) for human in ("BTC/USD", "BTC/USDT", "UBTC/USDC"))
    return tuple(dict.fromkeys([*supported_spot_pairs(venue), *(p for p in spelled if p)]))


@pytest.fixture(scope="module")
def reachable(tmp_path_factory: pytest.TempPathFactory) -> dict[str, set[str]]:
    """Every host the code can contact, mapped to the places in the code that name it."""

    from krellbot import cli, community, referral, telemetry
    from krellbot import secrets as kb_secrets
    from krellbot import venues as venues_package
    from krellbot.agent import tools_research
    from krellbot.ai import oauth
    from krellbot.ai.providers import PRESETS
    from krellbot.application import activation, checkout, history_fetch, license_activation
    from krellbot.data import kalshi_public
    from krellbot.data.instruments import InstrumentMetadataClient
    from krellbot.data.scheduled_venues import PUBLIC_CANDLE_HOSTS
    from krellbot.predictions import polymarket, public_http

    found: dict[str, set[str]] = defaultdict(set)
    requested: list[str] = []

    def add(source: str, *values: str) -> None:
        for value in values:
            found[_host(value)].add(source)

    def record(_opener, fullurl, data=None, timeout=None):
        requested.append(fullurl if isinstance(fullurl, str) else fullurl.full_url)
        raise _Refused("test: no network")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(urllib.request.OpenerDirector, "open", record)
        mp.setattr(socket.socket, "connect", _no_socket)
        mp.setattr(socket.socket, "connect_ex", _no_socket)
        mp.setattr(socket, "create_connection", _no_socket)
        mp.delenv("KRELLBOT_API", raising=False)
        mp.setattr(cli, "API_FILE", tmp_path_factory.mktemp("cli") / "api-base")

        # The scheduled tick: public candles for each venue it fetches.
        for venue, host in PUBLIC_CANDLE_HOSTS.items():
            add(f"tick candles: {venue}", host)

        # The scheduled tick: instrument rules for every venue a paper run can arm.
        for venue in sorted(kb_secrets.VENUES):
            transport = _RecordingGet()
            for pair in _pairs_to_try(venue):
                with contextlib.suppress(Exception):
                    InstrumentMetadataClient(transport).fetch_rules(venue, pair)
            assert transport.urls, f"the instrument-rules client asked nothing for {venue}"
            add(f"tick instrument rules: {venue}", *transport.urls)

        # Krell's load_candles: every venue it offers, through the real fetchers.
        for venue in tools_research.LOAD_VENUES:
            before = len(requested)
            for pair in _pairs_to_try(venue):
                with contextlib.suppress(Exception):
                    tools_research.default_public_fetch(venue, pair, "1h")
            assert len(requested) > before, f"Krell's candle loader requested nothing for {venue}"
            add(f"Krell load_candles: {venue}", *requested[before:])

        # Research's history fetch offers only tick hosts.
        for venue, host in history_fetch.history_hosts().items():
            add(f"research history fetch: {venue}", host)

        # Every venue adapter's base URL (the live venues and the order adapters).
        for name in venues_package.__all__:
            if name.endswith("Venue") and name != "Venue":
                module = sys.modules[getattr(venues_package, name).__module__]
                add(f"{module.__name__}.BASE_URL", module.BASE_URL)

        # Prediction markets: the keyless reader's allowlist and the adapters' bases.
        for provider, hosts in public_http._ALLOWED_HOSTS.items():
            add(f"prediction public data: {provider}", *hosts)
        add("prediction adapters", kalshi_public.BASE_URL, polymarket.GAMMA, polymarket.CLOB)

        # Krell's model providers and their sign-in endpoints.
        for preset in PRESETS.values():
            if preset.base_url:
                add(f"AI provider preset: {preset.id}", preset.base_url)
        add("OpenRouter sign-in", oauth.OPENROUTER_KEYS_URL)
        add("Sign in with ChatGPT", *oauth.CHATGPT_EGRESS_HOSTS)
        add("Sign in with ChatGPT", oauth.CHATGPT_TOKEN_URL, oauth.CHATGPT_DISCOVERY_URL)

        # krellbot.dev: telemetry, the license, the catalogue, checkout, device token, referral.
        add("telemetry", telemetry.DEFAULT_URL)
        add("device token", activation.device_token_url())
        add("checkout", checkout.checkout_session_url(), checkout.checkout_refund_url())
        add(
            "license and catalogue",
            license_activation.license_url(),
            license_activation.catalog_url(),
            license_activation.catalogue_list_url(),
        )
        add("referral attribution", referral.attribution_url(), referral.DEFAULT_URL)
        add("community packs", community.INDEX_URL, community.ALLOWED_HOST)

        # The command line's own hosts.
        add("cli license and catalogue bases", *cli.api_bases())
        add("cli legacy run", cli.DEMO_TICKERS)
        before = len(requested)
        with contextlib.suppress(Exception):
            cli._kraken_time_source()
        assert len(requested) > before, "doctor's clock source requested nothing"
        add("cli doctor clock", *requested[before:])

    return dict(found)


def _table_hosts(text: str) -> dict[str, list[str]]:
    """Backticked names in every table column whose header says 'host', with their rows."""

    def cells(line: str) -> list[str]:
        return [cell.strip() for cell in line.strip().strip("|").split("|")]

    out: dict[str, list[str]] = defaultdict(list)
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].startswith("|") and i + 1 < len(lines) and re.fullmatch(r"\|[\s:|-]+\|?", lines[i + 1].strip()):
            columns = [n for n, cell in enumerate(cells(lines[i])) if "host" in cell.lower()]
            i += 2
            while i < len(lines) and lines[i].startswith("|"):
                row = cells(lines[i])
                for n in columns:
                    for name in re.findall(r"`([^`]+)`", row[n] if n < len(row) else ""):
                        out[name].append(lines[i])
                i += 1
            continue
        i += 1
    return dict(out)


def _addresses_in_source() -> dict[str, set[str]]:
    """Hosts of every http(s) address written in the engine's source, docstrings aside."""

    out: dict[str, set[str]] = defaultdict(set)
    for path in sorted(SOURCE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                first = node.body[0] if node.body else None
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                    docstrings.add(id(first.value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                for url in _URL.findall(node.value):
                    host = urlsplit(url).hostname
                    if host:
                        out[host.lower()].add(f"{path.relative_to(REPO)}:{node.lineno}")
    return dict(out)


def test_every_host_the_code_can_contact_is_listed_in_the_telemetry_doc(reachable) -> None:
    listed = _table_hosts(DOC.read_text(encoding="utf-8"))
    missing = {host: sorted(sources) for host, sources in reachable.items() if host not in listed}
    assert missing == {}, f"docs/telemetry.md does not list these hosts: {missing}"


def test_every_host_the_telemetry_doc_lists_is_one_the_code_can_contact(reachable) -> None:
    listed = _table_hosts(DOC.read_text(encoding="utf-8"))
    malformed = sorted(name for name in listed if not _HOSTNAME.fullmatch(name))
    assert malformed == [], f"host cells must hold bare host names: {malformed}"
    unknown = {host: rows for host, rows in listed.items() if host not in reachable}
    assert unknown == {}, f"docs/telemetry.md lists hosts no code contacts: {unknown}"


def test_every_address_written_in_the_engine_is_a_host_it_contacts_or_named_as_never_contacted(reachable) -> None:
    addresses = _addresses_in_source()
    unexplained = {
        host: sorted(where)
        for host, where in addresses.items()
        if host not in reachable and host not in _LOOPBACK and host not in _NAMED_BUT_NEVER_CONTACTED
    }
    assert unexplained == {}, f"addresses in src/krellbot this test cannot trace to a request: {unexplained}"
    stale = sorted(host for host in _NAMED_BUT_NEVER_CONTACTED if host not in addresses or host in reachable)
    assert stale == [], f"no longer written in the code, or now contacted: {stale}"


class _SpyTransport:
    def __init__(self) -> None:
        self.posts: list[tuple[str, bytes, dict]] = []

    def post(self, url: str, body: bytes, headers: dict) -> None:
        self.posts.append((url, body, headers))


def test_the_backup_event_carries_only_the_keys_the_doc_lists_and_no_local_path(home: Path) -> None:
    from krellbot import telemetry
    from krellbot.storage import backup

    telemetry.set_enabled(home, True)
    spy = _SpyTransport()

    backup.notify_backup(home, transport=spy)

    ((url, body, _headers),) = spy.posts
    assert url == telemetry.DEFAULT_URL
    sent = json.loads(body)
    section = DOC.read_text(encoding="utf-8").split("## The backup event", 1)[1].split("\n## ", 1)[0]
    documented = {line.split("|")[1].strip().strip("`") for line in section.splitlines() if line.startswith("| `")}
    assert set(sent) == documented
    assert sent["event"] == "backup_completed"
    assert sent["install_id"] == json.loads((home / telemetry.CONFIG_FILE).read_text(encoding="utf-8"))["install_id"]
    assert str(home) not in body.decode("utf-8")
    assert home.name not in body.decode("utf-8")
