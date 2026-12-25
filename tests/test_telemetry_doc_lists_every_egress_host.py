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

A guard then reads the hosts written in ``src/krellbot`` (apart from docstrings,
and the citation literals in the prediction fee model’s SOURCES tuple while no
code in ``src/krellbot`` reads that tuple: see ``_fee_citations``)
and fails on one that none of those sources names, unless this file names it
as never contacted (``_NAMED_BUT_NEVER_CONTACTED``) or as no host at all
(``_SHAPED_LIKE_A_HOST``). It finds a host in three ways:

- inside an ``http(s)://`` address in a string;
- as a string that is a host name on its own and ends in a top-level domain
  it knows (every two-letter one, and ``_GENERIC_TLDS``);
- as the host of a URL the code builds after a literal ``http(s)://``, from
  literal text and the module's own string constants.

A URL built around a host the code holds only at run time fails unless
``_HOSTS_SET_AT_RUN_TIME`` names where that host comes from. A host the code
would put together any other way while it runs (split across strings, read
from a file, or ending in a domain this file does not know) is not seen, and
neither is a cited host that code reaches without writing the name SOURCES.

The doc's hosts are the backticked names in every table column whose header
says "host". Nothing here opens a socket: urllib's opener records and refuses
each request, and the socket layer refuses too. The source is read as text and
parsed; nothing in it is imported for the guard.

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
    "json-schema.org": "schema dialect identifier in research/experiment_manifest.py",
    "www.apple.com": "the DOCTYPE of the launchd plist that service/render.py writes",
    "schemas.microsoft.com": "the XML namespace of the Task Scheduler file that service/render.py writes",
}
# Strings in the code that have a host name's shape but are not hosts.
_SHAPED_LIKE_A_HOST = {
    "upload.tar.gz": "the file name api/app.py gives an uploaded home backup",
}
# URLs the code builds around a host it holds only at run time, by file and the
# expression that gives the host. Each says where that host comes from; any
# other such URL fails until it is named here.
_HOSTS_SET_AT_RUN_TIME = {
    ("src/krellbot/cli.py", "url.netloc"): "KRELLBOT_API HTTPS origin checked by cli._api_override",
    ("src/krellbot/data/spot_books.py", "host"): "spot_books._HOSTS allowlist checked by _fetch",
    ("src/krellbot/data/spot_books.py", "path"): "adjacent path starts with /, checked by recorded book requests",
    ("src/krellbot/api/serve.py", "self.bound_host"): "the workstation's own address, _BIND_HOST (127.0.0.1)",
}
# Generic top-level domains a bare host name in the code may end in, besides
# every two-letter one. A test below checks that each host the code contacts
# ends in one of them, so the scan knows every domain already in use.
_GENERIC_TLDS = frozenset(
    {
        "app",
        "biz",
        "cloud",
        "com",
        "dev",
        "exchange",
        "finance",
        "global",
        "info",
        "markets",
        "net",
        "network",
        "org",
        "pro",
        "tech",
        "trade",
        "vision",
        "xyz",
    }
)
_HOSTNAME = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+")
_BARE_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+([a-z]{2,63})", re.IGNORECASE)
_URL = re.compile(r"https?://[^\s'\"<>()]+")
_SCHEME = re.compile(r"https?://", re.IGNORECASE)
_HOST_END = re.compile(r"[/:?#]")
_TEMPLATE_FIELD = re.compile(r"\{[^{}]*\}|%(?:\([^)]*\))?[sdr]")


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

    from krellbot import chat_alerts, cli, community, referral, telemetry
    from krellbot import secrets as kb_secrets
    from krellbot import venues as venues_package
    from krellbot.agent import tools_research
    from krellbot.ai import oauth
    from krellbot.ai.providers import PRESETS
    from krellbot.application import activation, checkout, history_fetch, license_activation
    from krellbot.data import kalshi_public, spot_books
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

        # Validate the same destinations used by send(), without making a connection.
        mp.setenv("KRELLBOT_TELEGRAM_BOT_TOKEN", "1:fixture")
        mp.setenv("KRELLBOT_TELEGRAM_CHAT_ID", "1")
        mp.setenv("KRELLBOT_DISCORD_WEBHOOK", "https://discord.com/api/webhooks/1/fixture")
        mp.setenv("KRELLBOT_SLACK_WEBHOOK", "https://hooks.slack.com/services/a/b/fixture")
        for channel in chat_alerts.CHANNELS:
            destination = chat_alerts._destination(channel)
            assert destination is not None
            add(f"operations chat: {channel}", destination[0])

        for venue, host in spot_books._HOSTS.items():
            before = len(requested)
            spot_books.observe(venue, {"coinbase": "BTC-USD", "kraken": "XBTUSD"}[venue])
            assert len(requested) == before + 1
            assert requested[before].startswith(f"https://{host}/")
            add(f"spot book: {venue}", requested[before])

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
        # The engine validates this destination and the user's browser opens it.
        pending = checkout.start_subscription(tmp_path_factory.mktemp("test-store"), checkout.FakePaymentTransport())
        assert pending and pending["status"] == "pending"
        add("test subscription in browser", pending["url"])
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


def _is_bare_host(value: str) -> bool:
    """True for a string that is a host name on its own, in a top-level domain this file knows.

    A dotted name that is a module under ``src`` (``krellbot.ai``) is not a host.
    """
    match = _BARE_HOST.fullmatch(value)
    if match is None:
        return False
    tld = match.group(1).lower()
    if len(tld) != 2 and tld not in _GENERIC_TLDS:
        return False
    module = SOURCE.parent.joinpath(*value.split("."))
    return not (module.with_suffix(".py").is_file() or (module / "__init__.py").is_file())


def _module_strings(tree: ast.Module) -> dict[str, str]:
    """Names the module binds, at its top level, to one string."""
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name) and isinstance(value, ast.Constant) and isinstance(value.value, str):
            out[target.id] = value.value
    return out


def _built_url_host(node: ast.AST, names: dict[str, str]) -> tuple[str, list[str]] | None:
    """The host of a URL the code builds after a literal ``http(s)://``, or None for any other node.

    Returns the host and the source of each piece in it that is neither literal
    text nor one of the module's string constants (``names``). The URL may be an
    f-string, a ``+`` chain, a ``str.format`` call or a ``%`` template.
    """
    template = False
    if isinstance(node, ast.JoinedStr):
        pieces: list[ast.AST] = [v.value if isinstance(v, ast.FormattedValue) else v for v in node.values]
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        pieces = []

        def flatten(part: ast.AST) -> None:
            if isinstance(part, ast.BinOp) and isinstance(part.op, ast.Add):
                flatten(part.left)
                flatten(part.right)
            else:
                pieces.append(part)

        flatten(node)
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        pieces, template = [node.func.value], True
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        pieces, template = [node.left], True
    else:
        return None
    first = pieces[0] if pieces else None
    if not (isinstance(first, ast.Constant) and isinstance(first.value, str) and _SCHEME.match(first.value)):
        return None
    if template:
        host = _HOST_END.split(_SCHEME.sub("", first.value, count=1), maxsplit=1)[0]
        return host, ([ast.unparse(node)] if _TEMPLATE_FIELD.search(host) else [])
    text, unread = "", []
    for piece in pieces:
        if "://" in text and _HOST_END.search(text.split("://", 1)[1]):
            break
        if isinstance(piece, ast.Constant) and isinstance(piece.value, str):
            text += piece.value
        elif isinstance(piece, ast.Name) and piece.id in names:
            text += names[piece.id]
        else:
            text += "\0"
            unread.append(ast.unparse(piece))
    return _HOST_END.split(text.split("://", 1)[1], maxsplit=1)[0], unread


def _docstrings(tree: ast.Module) -> set[int]:
    """The ids of the docstring constants in a module."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _imported_from(relative: str, node: ast.ImportFrom) -> str:
    """The dotted name of the module that a ``from ... import`` in the file at ``relative`` reads."""
    if not node.level:
        return node.module or ""
    package = Path(relative).relative_to("src").with_suffix("").parts[:-1]
    return ".".join([*package[: len(package) - node.level + 1], *filter(None, [node.module])])


def _fee_citations(trees: dict[str, ast.Module]) -> tuple[set[ast.Constant], list[str]]:
    """The literal strings in the fee bibliography, and each place in ``src`` that could read it.

    The guard skips those literals only while no place reads the tuple. A request
    nested in it still counts. A read is any use of the name ``SOURCES`` in the
    fee model besides the assignment of the tuple; an import of that name, or of
    everything (``*``), from the fee model; a ``.SOURCES`` attribute or a
    ``SOURCES=`` match pattern anywhere; or a string, other than a docstring,
    holding the word ``SOURCES`` (as ``getattr`` needs). Code that reaches the
    tuple without writing its name is not seen.
    """
    fees = "src/krellbot/predictions/fees.py"
    statements = trees[fees].body if fees in trees else []
    bindings = [
        statement
        for statement in statements
        if isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(statement.targets[0], ast.Name)
        and statement.targets[0].id == "SOURCES"
        and isinstance(statement.value, ast.Tuple)
    ]
    targets = {id(statement.targets[0]) for statement in bindings}
    reads = []
    for relative, tree in trees.items():
        docstrings = _docstrings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                read = relative == fees and node.id == "SOURCES" and id(node) not in targets
            elif isinstance(node, ast.ImportFrom):
                imported = {"SOURCES", "*"} & {alias.name for alias in node.names}
                read = bool(imported) and _imported_from(relative, node) == "krellbot.predictions.fees"
            elif isinstance(node, ast.Attribute):
                read = node.attr == "SOURCES"
            elif isinstance(node, ast.MatchClass):
                read = "SOURCES" in node.kwd_attrs
            elif isinstance(node, ast.Constant) and isinstance(node.value, str | bytes) and id(node) not in docstrings:
                read = re.search(r"\bSOURCES\b", str(node.value)) is not None
            else:
                read = False
            if read:
                reads.append(f"{relative}:{node.lineno}")
    citations = {
        item
        for statement in bindings
        for item in statement.value.elts
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
    }
    return citations, reads


def _hosts_in_source() -> tuple[dict[str, set[str]], dict[tuple[str, str], set[str]]]:
    """Hosts written in the engine's source, apart from docstrings and unread fee citations, and where.

    Returns the hosts found (in an address, on their own, or built into a URL
    from literal text and module constants), and the URLs built around a host
    the code holds only at run time, keyed by file and the expression that
    gives the host.
    """

    found: dict[str, set[str]] = defaultdict(set)
    unread: dict[tuple[str, str], set[str]] = defaultdict(set)
    trees = {
        path.relative_to(REPO).as_posix(): ast.parse(path.read_text(encoding="utf-8"))
        for path in sorted(SOURCE.rglob("*.py"))
    }
    citations, reads = _fee_citations(trees)
    for relative, tree in trees.items():
        names = _module_strings(tree)
        docstrings = _docstrings(tree)
        for node in ast.walk(tree):
            if node in citations and not reads:
                continue
            where = f"{relative}:{getattr(node, 'lineno', 0)}"
            if node in citations:
                where += f" (cited in SOURCES, which is read at {', '.join(reads)})"
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                for url in _URL.findall(node.value):
                    host = urlsplit(url).hostname
                    if host:
                        # The webhook validators spell literal dots as regex escapes.
                        if relative == "src/krellbot/chat_alerts.py":
                            host = host.replace(r"\.", ".")
                        found[host.lower()].add(where)
                if _is_bare_host(node.value):
                    found[node.value.lower()].add(where)
                continue
            built = _built_url_host(node, names)
            if built is None:
                continue
            host, pieces = built
            if pieces:
                for piece in pieces:
                    unread[(relative, piece)].add(where)
            elif host:
                found[host.lower()].add(where)
    return dict(found), dict(unread)


def test_fee_citations_do_not_exempt_requests_to_the_same_host(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sys.modules[__name__], "REPO", tmp_path)
    monkeypatch.setattr(sys.modules[__name__], "SOURCE", tmp_path / "src" / "krellbot")
    fees = SOURCE / "predictions" / "fees.py"
    fees.parent.mkdir(parents=True)
    fees.write_text('SOURCES = ("An offline reference", "https://example.org/doc")', encoding="utf-8")
    assert _hosts_in_source() == ({}, {})
    fees.write_text(
        'SOURCES = ("https://example.org/doc", read("https://other.org/data"))\nread("https://example.org/data")',
        encoding="utf-8",
    )
    assert set(_hosts_in_source()[0]) == {"example.org", "other.org"}


@pytest.mark.parametrize(
    ("module", "code"),
    [
        ("predictions/fees.py", "def live():\n    return urlopen(SOURCES[-1].split()[0])\n"),
        ("predictions/fees.py", "def live():\n    *_, LIVE = SOURCES\n    return urlopen(LIVE)\n"),
        ("predictions/fees.py", "FEEDS = SOURCES[-1:]\n"),
        ("agent/feed.py", "from krellbot.predictions import fees\nurlopen(fees.SOURCES[-1])\n"),
        ("agent/feed.py", "from krellbot.predictions.fees import SOURCES as CITED\nurlopen(CITED[-1])\n"),
        (
            "predictions/feed.py",
            "from .fees import *\nurlopen([v for k, v in globals().items() if k.isupper()][-1][-1])\n",
        ),
        (
            "agent/feed.py",
            "import importlib\nurlopen(getattr(importlib.import_module('krellbot.predictions.fees'), 'SOURCES')[-1])\n",
        ),
        (
            "agent/feed.py",
            "match fees:\n    case Module(SOURCES=cited):\n        urlopen(cited[-1])\n",
        ),
        ("agent/feed.py", "urlopen(getattr(fees, b'SOURCES'.decode())[-1])\n"),
    ],
)
def test_fee_citations_count_once_code_in_src_can_read_them(tmp_path, monkeypatch, module: str, code: str) -> None:
    monkeypatch.setattr(sys.modules[__name__], "REPO", tmp_path)
    monkeypatch.setattr(sys.modules[__name__], "SOURCE", tmp_path / "src" / "krellbot")
    fees = SOURCE / "predictions" / "fees.py"
    fees.parent.mkdir(parents=True)
    fees.write_text('SOURCES = ("An offline reference", "https://feed.example.org/live")\n', encoding="utf-8")
    other = SOURCE / "agent" / "other.py"
    other.parent.mkdir(parents=True)
    # None of these reads the fee model's tuple.
    other.write_text(
        '"""Keeps its own SOURCES."""\nfrom krellbot.agent.lists import SOURCES\nNAME = "FEE_SOURCES"\n'
        "SOURCES = ['its own list']\nprint(SOURCES, _EXPORT_FEE_SOURCES)\n",
        encoding="utf-8",
    )
    assert _hosts_in_source() == ({}, {})
    reader = SOURCE / module
    reader.parent.mkdir(parents=True, exist_ok=True)
    reader.write_text((reader.read_text(encoding="utf-8") if reader.exists() else "") + code, encoding="utf-8")
    assert set(_hosts_in_source()[0]) == {"feed.example.org"}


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


def test_every_host_written_in_the_engine_is_one_it_contacts_or_named_as_never_contacted(reachable) -> None:
    written, _unread = _hosts_in_source()
    explained = {*reachable, *_LOOPBACK, *_NAMED_BUT_NEVER_CONTACTED, *_SHAPED_LIKE_A_HOST}
    unexplained = {host: sorted(where) for host, where in written.items() if host not in explained}
    assert unexplained == {}, f"hosts in src/krellbot this test cannot trace to a request: {unexplained}"
    named = {*_NAMED_BUT_NEVER_CONTACTED, *_SHAPED_LIKE_A_HOST}
    stale = sorted(host for host in named if host not in written or host in reachable)
    assert stale == [], f"no longer written in the code, or now contacted: {stale}"


def test_a_url_built_around_a_run_time_host_names_where_that_host_comes_from() -> None:
    _written, unread = _hosts_in_source()
    unnamed = {key: sorted(where) for key, where in unread.items() if key not in _HOSTS_SET_AT_RUN_TIME}
    assert unnamed == {}, f"URLs built around a host this test cannot read; name its source: {unnamed}"
    stale = sorted(key for key in _HOSTS_SET_AT_RUN_TIME if key not in unread)
    assert stale == [], f"no longer built this way: {stale}"


def test_the_bare_host_scan_knows_the_domain_of_every_host_the_code_contacts(reachable) -> None:
    unknown = sorted(host for host in reachable if host not in _LOOPBACK and not _is_bare_host(host))
    assert unknown == [], f"add the top-level domain of these hosts to _GENERIC_TLDS: {unknown}"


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
