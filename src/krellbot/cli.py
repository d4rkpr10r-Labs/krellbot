"""Krellbot local app. History is local. Orders go only to the Kraken demo host."""

import contextlib
import json
import os
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal
from pathlib import Path
from typing import Any

from krellbot import paths as kb_paths
from krellbot import sanitize as kb_sanitize
from krellbot import secrets as kb_secrets

# The paper tick's rules provider lives in the application layer, where the
# workstation's size preview reads it too (M30.5); this name stays importable.
from krellbot.application.paper import build_paper_rules_provider as _build_paper_rules_provider
from krellbot.journal import _EXPORT_SECRET_FIELDS, paper_entry_skip
from krellbot.pack import lint as kb_pack_lint

ROOT = Path(__file__).resolve().parents[1]
STATE = Path.home() / ".krellbot" / "state.json"
API_FILE = Path.home() / ".krellbot" / "api-base"
DEMO_HOST = "demo-futures.kraken.com"
DEMO_TICKERS = f"https://{DEMO_HOST}/derivatives/api/v3/tickers"
DEAD = "Payment failed. Access is cut off. The app will not start and will not send orders."
GRACE = "Payment failed. Access will be cut off."


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def catalog_path():
    local = Path.home() / ".krellbot" / "catalog.json"
    if local.exists():
        return local
    return None


def load_catalog():
    path = catalog_path()
    if path is None:
        return None
    return json.loads(path.read_text())


def packs_dir():
    return kb_paths.home() / "packs"


def load_user_packs():
    root = packs_dir()
    if not root.is_dir():
        return []
    packs = []
    for path in sorted(root.glob("*.json")):
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("id") and data.get("public_label"):
            data.setdefault("origin", "Written on this machine.")
            packs.append(data)
    return packs


def no_packs():
    print("No packs installed.")
    print(f"The pack format is open. Put a JSON file in {packs_dir()}/")
    print("Paid packs are a separate download. https://krellbot.dev")
    return 0


def load_state():
    if not STATE.exists():
        return {}
    return json.loads(STATE.read_text())


def save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2) + "\n")
    os.chmod(STATE, 0o600)


def _api_override(raw: str) -> str | None:
    """KRELLBOT_API is an HTTPS origin. Accept the old CLI /api suffix once."""
    if not raw.startswith("https://") or any(c.isspace() or c in "\\?#" for c in raw):
        return None
    try:
        url = urllib.parse.urlsplit(raw.rstrip("/"))
        if not url.hostname or url.username is not None or url.port == 0:
            return None
    except ValueError:
        return None
    if url.path not in ("", "/api"):
        return None
    return f"https://{url.netloc}/api"


def api_bases():
    bases = []
    override = _api_override(os.environ.get("KRELLBOT_API", ""))
    if override:
        bases.append(override)
    if API_FILE.exists():
        bases.append(API_FILE.read_text().strip().rstrip("/"))
    bases.extend(["https://krellbot.dev/api", "https://krellbot.pages.dev/api"])
    out = []
    for base in bases:
        if base and base not in out:
            out.append(base)
    return out


def post_json(url, payload):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"content-type": "application/json", "user-agent": "krellbot/0.1"},
        method="POST",
    )
    from krellbot.tls import urlopen

    with urlopen(req, timeout=20) as res:
        return json.loads(res.read().decode())


def check_license(key):
    last = None
    for base in api_bases():
        try:
            return post_json(base + "/license", {"key": key})
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode())
            except Exception:
                body = None
            if isinstance(body, dict) and body.get("status"):
                return body
            last = exc
        except Exception as exc:
            last = exc
    return {"status": "dead", "message": f"License check failed. {last}"}


def gate(allow_missing=False):
    state = load_state()
    key = state.get("license_key")
    if not key:
        if allow_missing:
            return state, {"status": "missing", "message": ""}
        print("Paste the license key from the Stripe receipt. krellbot setup <key>", file=sys.stderr)
        raise SystemExit(2)
    result = check_license(key)
    state["license_status"] = result.get("status")
    save_state(state)
    if result.get("status") == "grace":
        print(GRACE)
    if result.get("status") == "dead":
        print(result.get("message") or DEAD)
        raise SystemExit(2)
    return state, result


def sparkline(points, width=32):
    vals = [p[1] for p in points]
    if not vals:
        return ""
    lo, hi = min(vals), max(vals)
    span = hi - lo or 1
    blocks = "▁▂▃▄▅▆▇█"
    step = max(1, len(vals) // width)
    sampled = vals[::step][:width]
    return "".join(blocks[min(7, int((v - lo) / span * 7))] for v in sampled)


def find_pack(packs, key):
    key = key.lower().strip()
    for pack in packs:
        labels = {pack["id"].lower(), pack["public_label"].lower(), pack["public_label"][-1].lower()}
        if key in labels:
            return pack
    return None


def print_pack(pack, paid):
    label = pack.get("public_label") or pack.get("id") or "pack"
    if pack.get("spark") and pack.get("return_pct") is not None:
        print(f"{label}  {float(pack['return_pct']):+.1f}%  {sparkline(pack['spark'])}")
    else:
        print(label)
    window = f"{pack.get('window_start') or '?'} to {pack.get('window_end') or '?'}"
    venue = pack.get("venue_of_history") or "no venue yet"
    timeframe = pack.get("timeframe") or "?"
    trades = pack.get("trades", "?")
    drawdown = pack.get("max_drawdown_pct", "?")
    print(f"  {window}  {venue}  {timeframe}  {trades} trades  max drawdown {drawdown}%")
    if paid and pack.get("rule"):
        print(f"  {pack['rule']}")
    if pack.get("origin"):
        print(f"  {pack['origin']}")


def _print_dsl_pack(pack):
    """Print a DSL pack summary for `list`/`show`. Label is sanitize.text'd."""
    label = kb_sanitize.text(pack.get("label") or pack.get("id") or "pack")
    print(label)
    if pack.get("schema_version") == 1.1:
        from krellbot.pack.spot_plan import recurring_plan

        # recurring_plan assumes a linted plan. Listing does not lint, so an invalid plan claims nothing.
        if kb_pack_lint.check_document(pack):
            print("  Spot execution plan 1.1. Invalid. Check the file with krellbot lint.")
        elif recurring_plan(pack):
            print("  Spot execution plan 1.1. Recurring paper buys. See Operations for installment receipts.")
        elif isinstance(pack.get("execution"), dict) and "margin" in pack["execution"]:
            print("  Isolated margin plan 1.1. Inspection only. Cannot arm or backtest.")
        else:
            print("  Spot execution plan 1.1. Inspection only. Cannot arm or backtest.")
    timeframe = pack.get("timeframe") or "?"
    author = kb_sanitize.text(pack.get("author") or "")
    markets = pack.get("markets") or []
    pairs = ", ".join(m.get("pair", "?") for m in markets)
    venues = ", ".join(sorted({m.get("venue", "?") for m in markets}))
    print(f"  v{pack.get('version', '?')}  {timeframe}  {venues}  {pairs}")
    if author:
        print(f"  by {author}")
    if pack.get("origin"):
        print(f"  {kb_sanitize.text(pack['origin'])}")


COMMUNITY_BANNER = "Community pack. Unverified. No guarantee."


def _is_community_path(path) -> bool:
    """True if `path` lives under `<kb_home>/packs/community/`."""
    from krellbot import catalog as kb_catalog

    try:
        return kb_catalog.is_community(Path(path), kb_paths.home())
    except (OSError, ValueError):
        return False


def _print_prediction_pack(pack):
    name = pack.get("id")
    print(" ".join(kb_sanitize.text(name).split()) if isinstance(name, str) else "pack")
    print("  Prediction market paper strategy. Start from Markets.")


def _print_legacy_pack(pack, paid):
    """Print a legacy pack: same shape as before, plus the runnable marker."""
    print_pack(pack, paid)
    print("  legacy: not runnable")


def _list_user_packs():
    """Yield (path, kind, data) for every pack file under ~/.krellbot/packs
    and ~/.krellbot/packs/community/.

    `kind` is 'dsl' (spot), 'event_contract' (prediction), or 'legacy'.
    Skips files that fail IO or JSON parsing, and
    skips non-dict roots.
    """
    from krellbot.pack import discover

    return list(discover(kb_paths.home()))


def cmd_list():
    user = _list_user_packs()
    data = load_catalog()
    if not user and not data:
        return no_packs()
    if user:
        print("Your packs. The format is open.")
        print()
        for path, kind, pack in user:
            if kind in ("dsl", "spot_plan"):
                _print_dsl_pack(pack)
                if _is_community_path(path):
                    print(f"  {COMMUNITY_BANNER}")
                print()
            elif kind == "event_contract":
                _print_prediction_pack(pack)
                if _is_community_path(path):
                    print(f"  {COMMUNITY_BANNER}")
                print()
            else:
                _print_legacy_pack(pack, True)
                print()
    if not data:
        return 0
    _, result = gate(allow_missing=True)
    paid = result.get("status") in {"paid", "grace"}
    print(f"Catalog {data['updated']}  ${data['price_month_usd']}/month")
    print("Past results. Not a Krellbot fill.")
    methodology = data.get("methodology")
    if isinstance(methodology, str) and methodology.strip():
        print(kb_sanitize.text(methodology.strip(), max_len=240))
    print()
    packs = sorted(data["packs"], key=lambda p: p["return_pct"], reverse=True)
    for pack in packs:
        print_pack(pack, paid)
        print()
    return 0


def cmd_show(key):
    from krellbot.pack import discover

    found = None
    found_kind = None
    found_path = None
    for path, kind, data in discover(kb_paths.home()):
        ident = data.get("id") or data.get("label") or ""
        if isinstance(ident, str) and ident.lower() == key.lower():
            found = (path, data)
            found_kind = kind
            found_path = path
            break
    if found:
        _path, pack = found
        if found_kind in ("dsl", "spot_plan"):
            _print_dsl_pack(pack)
            if _is_community_path(found_path):
                print(f"  {COMMUNITY_BANNER}")
            print()
            print("No order sent. A pack file is not an order.")
        elif found_kind == "event_contract":
            _print_prediction_pack(pack)
            if _is_community_path(found_path):
                print(f"  {COMMUNITY_BANNER}")
        else:
            _print_legacy_pack(pack, True)
            print()
            print("No order sent. This pack was written on this machine.")
        return 0
    data = load_catalog()
    if not data:
        return no_packs()
    _, result = gate(allow_missing=True)
    pack = find_pack(data["packs"], key)
    if not pack:
        print(f"No pack named {key}. Use: krellbot list", file=sys.stderr)
        return 1
    print_pack(pack, result.get("status") in {"paid", "grace"})
    print()
    print("No order sent. This is the plan history.")
    return 0


def cmd_lint(path_arg):
    """Validate a pack JSON file. Exit 0 on a valid DSL pack or a legacy pack."""
    path = Path(path_arg)
    if not path.exists():
        print(f"No such file: {path_arg}", file=sys.stderr)
        return 1
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"invalid JSON: {exc}", file=sys.stderr)
        return 1
    if not isinstance(data, dict):
        print("pack must be a JSON object", file=sys.stderr)
        return 1
    if kb_pack_lint.is_legacy(data):
        print("legacy: not runnable")
        return 0
    errors = kb_pack_lint.check_document(data)
    if errors:
        for err in errors:
            print(f"{err['field']}: {err['message']}", file=sys.stderr)
        return 1
    print("ok")
    return 0


def cmd_search(query):
    data = load_catalog()
    if not data:
        return no_packs()
    _, result = gate(allow_missing=False)
    if result.get("status") not in {"paid", "grace"}:
        print(DEAD)
        return 2
    q = query.lower()
    hits = [p for p in data["packs"] if q in (p.get("public_label", "") + " " + p.get("rule", "")).lower()]
    if not hits:
        print("No packs match.")
        return 1
    for pack in hits:
        print_pack(pack, True)
        print()
    return 0


def download_catalog(key):
    import urllib.parse

    quoted = urllib.parse.quote(key, safe="")
    for base in api_bases():
        req = urllib.request.Request(
            base + "/catalog?key=" + quoted,
            headers={"user-agent": "krellbot/0.1"},
        )
        from krellbot.tls import urlopen

        try:
            with urlopen(req, timeout=20) as res:
                body = res.read()
        except Exception:
            continue
        path = Path.home() / ".krellbot" / "catalog.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        os.chmod(path, 0o600)
        return True
    return False


def cmd_setup(license_key):
    """Redeem an activation key into the signed license cache.

    The key is POSTed in the JSON body to ``/api/license``. It is not
    placed in a URL and it is not stored in ``state.json``. Exchange
    API keys are not involved.
    """
    import time

    from krellbot.application.license_activation import redeem

    outcome = redeem(str(license_key), home=kb_paths.home(), now=int(time.time()))
    print(outcome.message)
    if outcome.status not in {"paid", "grace"}:
        return 2
    if outcome.catalog_downloaded:
        print("Packs downloaded to this machine.")
    else:
        print("License cache written. Pack download failed. Run setup again when the site answers.")
    return 0


def cmd_keys_add(args):
    """Store exchange API key+secret in the OS keyring. No network. No license."""
    venue = args[0]
    file_path = None
    delete_file = False
    i_understand = False
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--file" and i + 1 < len(args):
            file_path = args[i + 1]
            i += 2
            continue
        if a == "--delete-file":
            delete_file = True
            i += 1
            continue
        if a == "--i-understand-plaintext":
            i_understand = True
            i += 1
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2
    if venue not in kb_secrets.CREDENTIAL_VENUES:
        print(f"Unknown venue: {venue}", file=sys.stderr)
        return 2
    if file_path is None:
        print("--file is required", file=sys.stderr)
        return 2

    key_file = Path(file_path)
    try:
        raw = key_file.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        print(f"Key file is not valid UTF-8: {file_path}", file=sys.stderr)
        return 2
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        print(f"No such file: {file_path}", file=sys.stderr)
        return 2

    kb_paths.ensure_layout()

    if i_understand:
        ack = kb_paths.ensure_layout() / "run" / "plaintext-ack"
        existing = ack.read_text(encoding="utf-8") if ack.exists() else ""
        if venue not in existing.split():
            payload = (existing + venue + "\n").encode("utf-8")
            kb_paths.atomic_write(ack, payload, mode=0o600)

    lines: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped)
    if len(lines) < 2:
        print("Key file needs two lines: API key, then secret.", file=sys.stderr)
        return 2

    key, secret = lines[0], lines[1]
    try:
        backend_name = kb_secrets.store(venue, key, secret)
    except RuntimeError as exc:
        print(f"Could not store credentials in the OS keychain ({type(exc).__name__}).", file=sys.stderr)
        return 1

    if delete_file:
        try:
            length = Path(file_path).stat().st_size
            fd = os.open(file_path, os.O_WRONLY | os.O_TRUNC)
            try:
                os.write(fd, b"\x00" * length)
                os.fsync(fd)
            finally:
                os.close(fd)
            Path(file_path).unlink()
        except FileNotFoundError:
            pass

    print(f"Stored in {backend_name}. Not sent to krellbot.dev.")
    return 0


def cmd_setup_kraken(path):
    """Alias for `keys add kraken --file <path>`. License-free path."""
    return cmd_keys_add(["kraken", "--file", path])


def demo_open():
    opener = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(DEMO_TICKERS, method="GET")
    try:
        with opener.open(req, timeout=15) as res:
            body = res.read(300)
            return res.status == 200 and b"tickers" in body
    except Exception:
        return False


def cmd_run(key):
    user = find_pack(load_user_packs(), key)
    if user:
        print_pack(user, True)
        print()
        print("No order sent. A pack file is not an order.")
        return 0
    data = load_catalog()
    if not data:
        return no_packs()
    state, result = gate(allow_missing=False)
    pack = find_pack(data["packs"], key)
    if not pack:
        print(f"No pack named {key}. Use: krellbot list", file=sys.stderr)
        return 1
    print_pack(pack, True)
    print()
    print(
        "Legacy catalog run does not place orders. Use the workstation for "
        "paper or for live grants on kraken/coinbase (paper-only release still "
        "refuses live send)."
    )
    if result.get("status") == "grace":
        print("No order sent.")
        return 0
    if not state.get("kraken_key") or not state.get("kraken_secret"):
        print("No Kraken key on this machine. No order sent.")
        return 0
    if not demo_open():
        print("Kraken demo did not accept an API call. No order sent.")
        print("This is the plan history.")
        return 0
    print("Demo host answered. No order sent until that path is verified.")
    return 0


def cmd_data_import_kraken_ohlcvt(args):
    """Import a Kraken OHLCVT zip into the local CSV cache."""
    if len(args) < 1:
        print("usage: krellbot data import kraken-ohlcvt <zip> --pair PAIR --timeframe TF", file=sys.stderr)
        return 2
    zip_path = Path(args[0])
    if not zip_path.exists():
        print(f"No such file: {zip_path}", file=sys.stderr)
        return 1
    pair = None
    tf = None
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--pair" and i + 1 < len(args):
            pair = args[i + 1]
            i += 2
            continue
        if a == "--timeframe" and i + 1 < len(args):
            tf = args[i + 1]
            i += 2
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2
    if pair is None or tf is None:
        print("--pair and --timeframe are required", file=sys.stderr)
        return 2
    from krellbot.data import TF_MS
    from krellbot.data.import_progress import ImportProgressError
    from krellbot.data.kraken_public import import_kraken_ohlcvt_cached

    if tf not in TF_MS:
        print(f"Unsupported timeframe: {tf}", file=sys.stderr)
        return 1
    kb_paths.ensure_layout()
    try:
        csv_path, digest, rows = import_kraken_ohlcvt_cached(zip_path, pair=pair, tf=tf, home=kb_paths.home())
    except ImportProgressError as exc:
        print(f"import refused: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {csv_path}  rows={rows}  sha256={digest[:12]}...")
    return 0


def cmd_backtest(args):
    """Run a backtest over a CSV (or fetched) candle series and print a receipt.

    The CLI parses flags, resolves the home/cache, then delegates the
    backtest to ``krellbot.application.research.ResearchService``. The
    legacy stdout sentence, the ``--json`` receipt shape, and the exit
    codes stay byte-identical for the cases the existing test suite
    pins (``tests/test_backtest_cache.py``,
    ``tests/test_legacy_cli.py``).
    """
    from krellbot.application.research import (
        CODE_GAPPED_DATA,
        CODE_INVALID_DATASET,
        CODE_INVALID_PACK,
        CODE_LEGACY_PACK_NOT_RUNNABLE,
        CODE_MISSING_PACK,
        CODE_PACK_HAS_NO_MARKET,
        CODE_UNSUPPORTED_TIMEFRAME,
        ResearchRequest,
        ResearchService,
    )
    from krellbot.data import TF_MS

    pack_arg = args[0] if args else None
    if pack_arg is None:
        print("Usage: krellbot backtest <pack.json> [--venue kraken|coinbase] [--data csv] [--json]", file=sys.stderr)
        return 2
    pack_path = Path(pack_arg)
    if not pack_path.exists():
        print(f"No such file: {pack_path}", file=sys.stderr)
        return 1
    try:
        _pack_peek = json.loads(pack_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"invalid JSON: {exc}", file=sys.stderr)
        return 1
    if not isinstance(_pack_peek, dict) or "schema_version" not in _pack_peek:
        print("pack must be a DSL pack JSON", file=sys.stderr)
        return 1

    venue = None
    data_csv = None
    slippage_mult = None
    fee_bps = None
    slippage_bps = None
    from_date = None
    to_date = None
    allow_gaps = False
    as_json = False
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--venue" and i + 1 < len(args):
            venue = args[i + 1]
            i += 2
            continue
        if a == "--data" and i + 1 < len(args):
            data_csv = args[i + 1]
            i += 2
            continue
        if a == "--slippage-mult" and i + 1 < len(args):
            try:
                slippage_mult = float(args[i + 1])
            except ValueError:
                print(f"invalid --slippage-mult: {args[i + 1]}", file=sys.stderr)
                return 1
            i += 2
            continue
        if a == "--fee-bps" and i + 1 < len(args):
            try:
                fee_bps = int(args[i + 1])
            except ValueError:
                print(f"invalid --fee-bps: {args[i + 1]}", file=sys.stderr)
                return 1
            i += 2
            continue
        if a == "--slippage-bps" and i + 1 < len(args):
            try:
                slippage_bps = int(args[i + 1])
            except ValueError:
                print(f"invalid --slippage-bps: {args[i + 1]}", file=sys.stderr)
                return 1
            i += 2
            continue
        if a == "--from" and i + 1 < len(args):
            from_date = args[i + 1]
            i += 2
            continue
        if a == "--to" and i + 1 < len(args):
            to_date = args[i + 1]
            i += 2
            continue
        if a == "--allow-gaps":
            allow_gaps = True
            i += 1
            continue
        if a == "--json":
            as_json = True
            i += 1
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2

    if venue not in {"kraken", "coinbase"}:
        print("--venue must be kraken or coinbase", file=sys.stderr)
        return 1
    tf = _pack_peek.get("timeframe")
    if tf not in TF_MS:
        print(f"pack timeframe unsupported: {tf}", file=sys.stderr)
        return 1
    match = next((m for m in _pack_peek.get("markets") or [] if m.get("venue") == venue), None)
    pair = match.get("pair") if match else None
    if pair is None:
        print("pack has no markets", file=sys.stderr)
        return 1

    if data_csv is None:
        # No CSV given: prime the local candle cache before delegating. The
        # legacy path prints the cache notice and refuses with the type-only
        # message the existing test pins. We then pass the cache CSV path to
        # the service as the dataset so the service reads exactly the bytes
        # the cache holds (and records that sha256 in the receipt).
        from krellbot.data import cache_path, read_cache, write_cache

        home = kb_paths.home()
        cached = read_cache(home, venue, pair, tf)
        if cached is None:
            try:
                fetched = _default_fetch(venue, pair, tf, _default_transport())
            except Exception as exc:  # network / venue error: name only, never the message
                print(
                    f"could not fetch public {venue} candles ({type(exc).__name__}); pass --data <csv>",
                    file=sys.stderr,
                )
                return 1
            if not fetched:
                print(f"no public candles for {venue} {pair} {tf}; pass --data <csv>", file=sys.stderr)
                return 1
            write_cache(home, venue, pair, tf, fetched)
            print(f"fetched {len(fetched)} {tf} candles from {venue} public data (cached)", file=sys.stderr)
        dataset_csv = cache_path(home, venue, pair, tf)
    else:
        dataset_csv = Path(data_csv)
        if not dataset_csv.exists():
            print(f"No such file: {dataset_csv}", file=sys.stderr)
            return 1

    from datetime import datetime, timezone

    from_ms = None
    to_ms = None
    if from_date:
        try:
            from_ms = int(datetime.strptime(from_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
        except ValueError:
            print(f"invalid --from: {from_date}", file=sys.stderr)
            return 1
    if to_date:
        try:
            to_ms = int(datetime.strptime(to_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
        except ValueError:
            print(f"invalid --to: {to_date}", file=sys.stderr)
            return 1

    svc = ResearchService(home=kb_paths.home(), fetch=None)
    result = svc.run(
        ResearchRequest(
            pack_path=pack_path,
            dataset_csv=dataset_csv,
            venue=venue,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            slippage_mult=slippage_mult,
            from_ms=from_ms,
            to_ms=to_ms,
            allow_gaps=allow_gaps,
        )
    )

    if not result.ok:
        code = result.refusal["code"] if result.refusal else ""
        msg = result.refusal["message"] if result.refusal else ""
        if code == CODE_MISSING_PACK:
            print(msg, file=sys.stderr)
            return 1
        if code in {CODE_INVALID_PACK, CODE_LEGACY_PACK_NOT_RUNNABLE, CODE_PACK_HAS_NO_MARKET}:
            print(msg, file=sys.stderr)
            return 1
        if code == CODE_UNSUPPORTED_TIMEFRAME:
            print(f"pack timeframe unsupported: {tf}", file=sys.stderr)
            return 1
        if code == CODE_GAPPED_DATA:
            print(msg, file=sys.stderr)
            return 1
        if code == CODE_INVALID_DATASET:
            print(f"No such file: {dataset_csv}", file=sys.stderr) if dataset_csv is not None else print(
                msg, file=sys.stderr
            )
            return 1
        print(msg or "backtest refused", file=sys.stderr)
        return 1

    receipt = result.legacy_receipt
    if as_json:
        print(json.dumps(receipt))
    else:
        m = receipt["metrics"]
        print(f"{receipt['from']} -> {receipt['to']}  {receipt['venue']} {receipt['pair']} {receipt['tf']}")
        print(f"  total_return_pct: {m['total_return_pct']:.4f}")
        print(f"  cagr_pct:         {m['cagr_pct']}")
        print(f"  max_drawdown_pct: {m['max_drawdown_pct']:.4f}")
        print(f"  return_to_dd:     {m['return_to_dd']}")
        print(f"  trade_count:      {m['trade_count']}")
        print(f"  exposure_pct:     {m['exposure_pct']:.4f}")
        bh = m["buy_and_hold"]
        print(f"  buy_and_hold total_return_pct: {bh['total_return_pct']:.4f}")
    return 0


def usage():
    print(
        "Usage: krellbot list | show <plan> | search <text> | setup <license-key> | setup-kraken <key-file> | keys add <venue> --file <path> | run <plan> | lint <pack.json> | tradingview-send | backtest <pack.json> [--venue kraken|coinbase] [--data csv] [--json] | data import kraken-ohlcvt <zip> --pair PAIR --timeframe TF | arm <pack.json> --venue kraken|coinbase --mode paper|live [--paper-balance USD] | disarm --venue NAME --pair PAIR | stop --venue NAME --pair PAIR --price N | tick [--venue NAME] [--offline-candles csv] | status [--venue NAME] | journal --tail N | service install|uninstall|status [--dry-run] [--root PATH] | backup create --out PATH | backup restore --from PATH | doctor [--json] | workstation|ui [--port N] [--dist PATH] [--open] | community list | community install <id> | telemetry enable | telemetry disable | telemetry show | mcp",
        file=sys.stderr,
    )
    return 2


def cmd_uninstall_help() -> int:
    """Honest pointer only — not a product uninstall surface.

    The engine CLI has no top-level uninstall that removes the release
    install. Point at the installer uninstall flow and at
    ``krellbot service uninstall`` for the scheduler unit.
    """
    print(
        "There is no top-level `krellbot uninstall` product command.",
        file=sys.stderr,
    )
    print(
        "Remove the site install with the installer's uninstall flow "
        "(retains $KRELLBOT_HOME by default; pass --purge-data inside "
        "the installer to delete it).",
        file=sys.stderr,
    )
    print(
        "Remove only the hourly scheduler unit with: krellbot service uninstall",
        file=sys.stderr,
    )
    return 2


def _new_correlation_id() -> str:
    """Return a short opaque correlation id for service calls."""
    import secrets as _secrets

    return _secrets.token_hex(9)


def _render_paper_arm_cli(result, pack_arg: str) -> int:
    """Translate a paper-arm service result to legacy CLI stdout and exit code.

    Return codes: 0 success, 1 state refusal, 2 invalid input. The service
    emits the legacy sentence in `result.message`; the community banner is
    re-printed here for symmetry with the legacy live path.
    """
    from krellbot.application import paper as kb_paper

    if result.code == kb_paper.CODE_ARMED:
        print(result.message, flush=True)
        if _is_community_path(Path(pack_arg).resolve()):
            print(COMMUNITY_BANNER, flush=True)
        return 0
    if result.code == kb_paper.CODE_ALREADY_ARMED:
        print(result.message, flush=True)
        return 1
    if result.code in (
        kb_paper.CODE_UNKNOWN_VENUE,
        kb_paper.CODE_INVALID_PACK,
        kb_paper.CODE_LEGACY_PACK_NOT_RUNNABLE,
        kb_paper.CODE_PACK_HAS_NO_MARKET,
        kb_paper.CODE_INVALID_BALANCE,
        kb_paper.CODE_INVALID_REQUEST,
    ):
        print(result.message, flush=True)
        return 2
    if result.code == kb_paper.CODE_MINIMUM_NOT_MET:
        print(result.message, flush=True)
        return 1
    # Unknown refusal code — fail closed, message is already safe (no secrets).
    print(result.message, flush=True)
    return 2


def _render_disarm_cli(result) -> int:
    from krellbot.application import paper as kb_paper

    if result.code == kb_paper.CODE_DISARMED:
        print(result.message, flush=True)
        return 0
    if result.code == kb_paper.CODE_NOT_ARMED:
        print(result.message, flush=True)
        return 1
    if result.code == kb_paper.CODE_UNKNOWN_VENUE:
        print(result.message, flush=True)
        return 2
    print(result.message, flush=True)
    return 2


def _render_stop_cli(result) -> int:
    from krellbot.application import paper as kb_paper

    if result.code == kb_paper.CODE_STOP_RAISED:
        print(result.message, flush=True)
        return 0
    if result.code in (
        kb_paper.CODE_NOT_ARMED,
        kb_paper.CODE_INVALID_STOP,
        kb_paper.CODE_NO_RESTING_STOP,
        kb_paper.CODE_TICK_RUNNING,
        kb_paper.CODE_STOP_NOT_APPLIED,
    ):
        print(result.message, flush=True)
        return 1
    if result.code == kb_paper.CODE_UNKNOWN_VENUE:
        print(result.message, flush=True)
        return 2
    print(result.message, flush=True)
    return 2


def cmd_arm(args):
    """`krellbot arm <pack.json> --venue V --mode M [--paper-balance USD]`.

    Paper mode delegates to the application service so validation, persistence,
    and pause semantics share a single boundary. Live mode still routes through
    `run.arm_pack` for paper-only / gate / key diagnostics, but does not prompt
    ``Type LIVE`` — successful live arm is the workstation ``live.arm`` path
    after an operator grant (M10.1 / M13.5).
    """
    from krellbot import secrets as kb_secrets_mod
    from krellbot.application.paper import PaperService
    from krellbot.run import arm_pack

    if not args:
        print(
            "usage: krellbot arm <pack.json> --venue kraken|coinbase --mode paper|live [--paper-balance USD]",
            file=sys.stderr,
        )
        return 2
    pack_arg = args[0]
    venue = None
    mode = None
    paper_balance = None
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--venue" and i + 1 < len(args):
            venue = args[i + 1]
            i += 2
            continue
        if a == "--mode" and i + 1 < len(args):
            mode = args[i + 1]
            i += 2
            continue
        if a == "--paper-balance" and i + 1 < len(args):
            try:
                paper_balance = Decimal(args[i + 1])
            except (ValueError, ArithmeticError):
                print(f"invalid --paper-balance: {args[i + 1]}", file=sys.stderr)
                return 2
            i += 2
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2
    if venue is None or mode is None:
        print("--venue and --mode are required", file=sys.stderr)
        return 2

    if mode == "paper":
        # Pre-check pack on disk so the CLI can print the legacy sentence.
        if not Path(pack_arg).exists():
            print(f"no such pack: {pack_arg}", flush=True)
            return 2
        try:
            pack_data = json.loads(Path(pack_arg).read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"invalid JSON: {exc}", flush=True)
            return 2
        if not isinstance(pack_data, dict):
            print("pack must be a JSON object", flush=True)
            return 2
        from krellbot.pack import lint as kb_pack_lint

        if kb_pack_lint.is_legacy(pack_data):
            print("legacy: not runnable", flush=True)
            return 2
        from krellbot.pack.spot_plan import recurring_plan

        errors = kb_pack_lint.check_document(pack_data) if recurring_plan(pack_data) else kb_pack_lint.check(pack_data)
        if errors:
            for err in errors:
                print(f"{err['field']}: {err['message']}", flush=True)
            return 2
        service = PaperService(home=kb_paths.home())
        result = service.arm(
            Path(pack_arg),
            venue=venue,
            mode=mode,
            paper_balance=paper_balance,
            correlation_id=_new_correlation_id(),
        )
        return _render_paper_arm_cli(result, pack_arg)

    if mode == "live":
        from krellbot.cli_keys import _probe

        def key_check(venue_arg):
            try:
                api_key, api_secret = kb_secrets_mod.get(venue_arg)
            except (FileNotFoundError, ValueError, PermissionError):
                return None
            probe = _probe(venue_arg, api_key, api_secret)
            return probe.to_key_perms()

        # Never pass skip_confirm from the CLI: live arm confirmation is the
        # workstation grant. arm_pack refuses without prompting Type LIVE.
        rc = arm_pack(
            Path(pack_arg),
            venue=venue,
            mode=mode,
            paper_balance=paper_balance,
            confirm_fn=None,
            key_check=key_check,
            skip_confirm=False,
        )
        if rc == 0 and _is_community_path(Path(pack_arg).resolve()):
            print(COMMUNITY_BANNER, flush=True)
        return rc

    print(f"unknown mode: {mode}", flush=True)
    return 2


def cmd_disarm(args):
    """`krellbot disarm --venue V --pair P`.

    Paper and live disarms share the same config-only path; the service
    owns the business outcome and the CLI renders the legacy sentence.
    """
    from krellbot.application.paper import PaperService

    venue = None
    pair = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--venue" and i + 1 < len(args):
            venue = args[i + 1]
            i += 2
            continue
        if a == "--pair" and i + 1 < len(args):
            pair = args[i + 1]
            i += 2
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2
    if venue is None or pair is None:
        print("--venue and --pair are required", file=sys.stderr)
        return 2
    service = PaperService(home=kb_paths.home())
    result = service.disarm(venue=venue, pair=pair, correlation_id=_new_correlation_id())
    return _render_disarm_cli(result)


def cmd_stop(args):
    """`krellbot stop --venue V --pair P --price N`."""
    from krellbot.application.paper import PaperService

    venue = None
    pair = None
    price = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--venue" and i + 1 < len(args):
            venue = args[i + 1]
            i += 2
            continue
        if a == "--pair" and i + 1 < len(args):
            pair = args[i + 1]
            i += 2
            continue
        if a == "--price" and i + 1 < len(args):
            try:
                price = Decimal(args[i + 1])
            except (ValueError, ArithmeticError):
                print(f"invalid --price: {args[i + 1]}", file=sys.stderr)
                return 2
            i += 2
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2
    if venue is None or pair is None or price is None:
        print("--venue, --pair, --price are required", file=sys.stderr)
        return 2
    service = PaperService(home=kb_paths.home())
    result = service.raise_stop(
        venue=venue,
        pair=pair,
        new_stop=price,
        correlation_id=_new_correlation_id(),
    )
    return _render_stop_cli(result)


class CandleFetchError(RuntimeError):
    """Raised when the public candle fetch fails during tick.

    The wrapped type name and the closed ``failure_code`` (derived from the
    chained exception's class and HTTP status) are the only things the
    engine surfaces to the operator — the original exception's message and
    any secret it carried are not echoed. Tests inject `fetch` so the real
    HTTP functions are never called.
    """

    def __init__(self, exc_type_name: str, *, pair: str | None = None):
        self.exc_type_name = exc_type_name
        self.pair = pair
        super().__init__(exc_type_name)

    @property
    def failure_code(self) -> str:
        """The closed feed failure code derived from the chained exception."""
        return feed_failure_code(self)


# Closed set served by `/api/v1/paper/health`. Mirrored in api/app.py.
FEED_FAILURE_CODES = frozenset(
    {"timeout", "dns_or_network", "tls", "region_or_permission", "rate_limited", "venue_error"}
)


def _classify_one_fetch_failure(exc: BaseException) -> str | None:
    """Classify a single exception by its class and HTTP status, or None."""
    import socket
    import ssl
    import urllib.error

    if isinstance(exc, urllib.error.HTTPError):
        status = exc.code if type(exc.code) is int else None
        if status == 429:
            return "rate_limited"
        if status in (403, 451):
            return "region_or_permission"
        return "venue_error"
    if isinstance(exc, urllib.error.URLError):
        # urllib wraps the socket failure in `.reason` instead of chaining it.
        if isinstance(exc.reason, ssl.SSLError):
            return "tls"
        if isinstance(exc.reason, TimeoutError):
            return "timeout"
        return "dns_or_network"
    if isinstance(exc, ssl.SSLError):
        return "tls"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, (socket.gaierror, socket.herror, ConnectionError)):
        return "dns_or_network"
    return None


def feed_failure_code(exc: BaseException) -> str:
    """Derive a closed failure code for a failed candle fetch.

    Walks the exception chain the way a traceback does (``__cause__``, else
    an unsuppressed ``__context__``) and returns the first classification by
    exception class or HTTP status. Messages are never read. Anything
    unclassified is ``venue_error``.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(seen) < 16:
        seen.add(id(current))
        code = _classify_one_fetch_failure(current)
        if code is not None:
            return code
        if current.__cause__ is not None:
            current = current.__cause__
        elif not current.__suppress_context__:
            current = current.__context__
        else:
            current = None
    return "venue_error"


LIVE_TICK_REFUSED = "live is off; set KRELLBOT_ENABLE_LIVE=1 to tick a live pack"
PAPER_ONLY_TICK_REFUSED = "This is a paper-only release. The live tick was refused."


def _default_fetch(venue: str, pair: str, tf: str, transport, *, include_forming: bool = False):
    """Dispatch to the real public fetch for `venue`.

    The scheduled tick's venue set and its dispatch live in
    `krellbot.data.scheduled_venues` (`fetch_public_candles`); this name stays
    the tick's seam, so tests and the scheduler keep injecting or reaching it
    here. Coinbase given the default transport gets its own public transport
    (`_public_candle_transport`); every other call passes through unchanged.
    """
    from krellbot.data import scheduled_venues

    transport = _public_candle_transport(venue, transport)
    return scheduled_venues.fetch_public_candles(venue, pair, tf, transport, include_forming=include_forming)


def _public_candle_transport(venue: str, transport):
    """The transport `venue`'s public candle fetch should use, given the caller's.

    Coinbase's candle fetch calls `get(url, params)` and needs the params in
    the query string. The default execution transport (`_default_transport()`,
    Kraken's `get(url, headers)`) would send them as headers, so for Coinbase
    that one transport becomes `coinbase_public.HttpTransport`. Every other
    venue, and any injected transport, is returned unchanged.
    """
    from krellbot.venues.kraken import HttpTransport as KrakenHttpTransport

    if venue == "coinbase" and isinstance(transport, KrakenHttpTransport):
        from krellbot.data.coinbase_public import HttpTransport

        return HttpTransport()
    return transport


class _PaperPriceFetch:
    """Fetch wrapper: request forming bars when the callable supports it.

    Whether it does is read from its signature before the first call (for the
    scheduler's ``_public_tick_fetch``, from the ``_default_fetch`` it calls),
    so a TypeError raised inside a read fails that read: it is never sent
    again as a closed-only read. Four-argument fakes that take no
    ``include_forming`` get the closed-only call and leave ``keeps_forming``
    False, so the signal reader does not drop bars the fake already treats as
    actionable.
    """

    def __init__(self, fetch) -> None:
        from inspect import signature

        self._fetch = fetch
        self.keeps_forming = True
        try:
            parameters = signature(_default_fetch if fetch is _public_tick_fetch else fetch)
        except (TypeError, ValueError):
            return  # Unknown signature: require the normal public contract.
        try:
            parameters.bind(None, None, None, None, include_forming=True)
        except TypeError:
            # One that takes neither call keeps the public call and fails as a read.
            with contextlib.suppress(TypeError):
                parameters.bind(None, None, None, None)
                self.keeps_forming = False

    def __call__(self, venue: str, pair: str, tf: str, transport):
        if self.keeps_forming:
            return self._fetch(venue, pair, tf, transport, include_forming=True)
        return self._fetch(venue, pair, tf, transport)


def _public_tick_fetch(venue: str, pair: str, tf: str, _execution_transport, **options):
    from krellbot.data.spot_public import public_transport_for

    return _default_fetch(venue, pair, tf, public_transport_for(venue), **options)


def _default_transport():
    """Build the default Kraken-shaped transport (urllib-backed).

    Tests inject a fake. CoinbaseVenue expects the same shape (post/get).
    """
    from krellbot.venues.kraken import HttpTransport

    return HttpTransport()


def _ensure_paper_instrument_rules(home, armed_list, *, transport) -> None:
    """Persist public instrument rules for paper-armed pairs before a tick.

    Production path for `$KRELLBOT_HOME/run/instrument-rules.json`. A
    missing write left non-SUI paper arms (including wave ``XXBTZUSD``)
    journaling ``metadata_refusal`` solely for missing rules. Failures
    are swallowed; the rules provider still refuses typed codes.
    """
    from krellbot.data.instruments import ensure_instrument_rules

    paper = [a for a in armed_list if getattr(a, "mode", None) == "paper"]
    if not paper:
        return
    by_venue: dict[str, list[str]] = {}
    for armed in paper:
        by_venue.setdefault(armed.venue, []).append(armed.pair)
    from krellbot.data.expanded_spot import MARKETS, load, refresh

    for venue, pairs in by_venue.items():
        if venue in MARKETS:
            for pair in pairs:
                try:
                    load(home, venue, pair)
                except ValueError:
                    # No refresh failure ever fails the tick: the rules provider emits the typed refusal.
                    with contextlib.suppress(Exception):
                        refresh(home, venue, pair)
            continue
        ensure_instrument_rules(home, venue=venue, pairs=pairs, transport=transport)


def _candle_rules(armed, home):
    """Resolve the tick's timeframe from its strategy, or None if unreadable."""
    from krellbot.application.packs import read_pack_file

    if home is not None:
        from krellbot.run import RULES_UNAVAILABLE, reads_kept_copy, tick_rules

        if reads_kept_copy(armed):
            rules, held = tick_rules(home, armed)
            return None if held == RULES_UNAVAILABLE else rules
    return read_pack_file(armed.pack_path)


def _no_rules_to_read(armed, home) -> bool:
    return _candle_rules(armed, home) is None


def _skip_runs_without_rules(price_reader, armed_list, home):
    """``price_reader`` for a paper venue, except that a run with no rules to follow reads no candle.

    Its interval is unknown, and candles read at a guessed one could fill its
    stop on a low from before it bought, so it reads none, which is not an
    exchange error: its tick records why (``run.RULES_UNAVAILABLE``), Close says
    so, and the venue's other runs are read as usual. The same online and offline.
    """
    by_pair = {a.pair: a for a in armed_list}

    def reader(venue: str, pair: str):
        armed = by_pair.get(pair)
        if armed is not None and _no_rules_to_read(armed, home):
            return []
        return price_reader(venue, pair)

    return reader


def _pack_timeframe(armed, *, home=None) -> str | None:
    """Read the pack timeframe for an armed record, or None on refusal."""
    try:
        data = _candle_rules(armed, home)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    tf = data.get("timeframe")
    return str(tf) if tf else None


def _build_fetch_reader(armed_list, *, fetch, transport, home=None):
    """Load the pack whose pair is being read, then call `fetch`.

    The exception type name is the only text that escapes. The exception
    message is not surfaced.
    """
    by_pair = {a.pair: a for a in armed_list}

    def reader(venue: str, pair: str):
        armed = by_pair.get(pair)
        if armed is None:
            raise CandleFetchError("ValueError", pair=pair)
        data = _candle_rules(armed, home)
        if data is None:
            return []
        if not data.get("timeframe"):
            raise CandleFetchError("ValueError", pair=pair)
        try:
            candles = fetch(venue, pair, data["timeframe"], transport)
            return list(candles or [])
        except CandleFetchError as exc:
            raise CandleFetchError(exc.exc_type_name, pair=pair) from exc
        except Exception as exc:
            raise CandleFetchError(type(exc).__name__, pair=pair) from exc

    return reader


def _closed_signal_reader(price_reader, armed_list, *, clock, keeps_forming=None, home=None):
    """Wrap a price reader so strategy evaluation sees only closed bars.

    A bar counts as closed only if it had closed at the earlier of the clock
    readings taken just before and just after the read, so a clock that steps
    back during the read moves the cut back with it. A candle that closes
    while its prices are being read can still carry a provisional close: the
    strategy does not decide on it in this check, and the tick says so. A
    check decides only the newest closed candle, so the next check decides it
    unless a newer candle has closed by then.

    When ``keeps_forming`` is provided and returns False (fetch did not retain
    a forming bar), return the price series unchanged — fakes that already
    emit closed-only / last-bar series stay compatible. When it returns True
    and the pack's interval cannot be read, refuse the read
    (``UnknownCandleTimeframe``) rather than pass a forming bar on. The
    interval is the one the tick follows (``_candle_rules``): a paper run's
    kept copy while its strategy file cannot be read. An empty read, as for a
    run with no rules to follow (``_skip_runs_without_rules``), has no bar to
    pass on and is returned as it is.
    """
    from krellbot.data.candles import TF_MS, drop_forming

    by_pair = {a.pair: a for a in armed_list}

    def reader(venue: str, pair: str):
        started_ms = int(clock() * 1000)
        candles = list(price_reader(venue, pair) or [])
        if keeps_forming is not None and not keeps_forming():
            return candles
        armed = by_pair.get(pair)
        if not candles:
            return candles  # no bar to pass on, as for a run with no rules to follow (``_skip_runs_without_rules``)
        if armed is None:
            tf = None
        else:
            # Without a home, the file alone, by the call made before homes were passed.
            tf = _pack_timeframe(armed) if home is None else _pack_timeframe(armed, home=home)
        if tf not in TF_MS:
            if home is not None and armed is not None and tf is None and _no_rules_to_read(armed, home):
                return []
            if keeps_forming is None:
                return candles
            raise CandleFetchError("UnknownCandleTimeframe", pair=pair)
        ended_ms = int(clock() * 1000)
        closed = drop_forming(candles, tf, min(started_ms, ended_ms))
        if len(closed) < len(drop_forming(candles, tf, max(started_ms, ended_ms))):
            line = (
                f"{venue} {pair}: skipped a candle that closed during the price read;"
                " the next check uses it unless a newer candle has closed by then"
            )
            print(kb_sanitize.text(line, max_len=200), flush=True)
        return closed

    return reader


def _timeframe_for_armed(armed_list, *, home=None):
    """Build pair -> timeframe lookup from armed packs."""
    by_pair = {a.pair: a for a in armed_list}

    def timeframe_for_pair(pair: str) -> str:
        armed = by_pair.get(pair)
        if armed is None:
            return "1h"
        return _pack_timeframe(armed, home=home) or "1h"

    return timeframe_for_pair


def _build_offline_reader(offline: Path):
    """Build the `--offline-candles` reader from a CSV file."""

    def reader(venue: str, pair: str):
        from krellbot.pack.model import Candle

        text = offline.read_text(encoding="utf-8")
        candles = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("ts_ms,"):
                continue
            parts = line.split(",")
            if len(parts) != 6:
                continue
            try:
                candles.append(
                    Candle(
                        ts_ms=int(parts[0]),
                        open=Decimal(parts[1]),
                        high=Decimal(parts[2]),
                        low=Decimal(parts[3]),
                        close=Decimal(parts[4]),
                        volume=Decimal(parts[5]),
                    )
                )
            except (ValueError, ArithmeticError):
                continue
        return candles

    return reader


def _live_tick_start(home, armed_list):
    """Pick a granted arm for adapter startup. run.tick still gates each arm."""
    from krellbot.application import live_gate

    for armed in armed_list:
        result = live_gate.check_live_tick(
            home, venue=armed.venue, pair=armed.pair, entries_paused=armed.entries_paused
        )
        # Only a missing market grant can be local to this arm. A restore
        # fence or any other refusal must stop startup before key access.
        if result.code != live_gate.CODE_LIVE_NOT_AUTHORIZED:
            break
    return armed, result


def venue_for_tick(home, armed_list, *, transport, fetch):
    """Build the venue object and reader for one venue's armed packs.

    Returns `(venue_obj, reader)` or a refusal string. A string is printed
    and the tick exits 1. The string never contains a key.
    """
    from krellbot.application import live_gate as kb_live_gate
    from krellbot.venues.base import WithdrawCapableError
    from krellbot.venues.coinbase import CoinbaseVenue
    from krellbot.venues.kraken import KrakenVenue
    from krellbot.venues.paper import PaperVenue

    armed = armed_list[0]
    modes = {a.mode for a in armed_list}
    if modes != {"paper"} and modes != {"live"}:
        return "mixed paper and live arms; tick refused"

    if armed.mode == "paper":
        from krellbot.run import _now_seconds as _run_now_seconds

        # Paper venue keeps forming bars for fill/mark pricing; the tick
        # signal reader drops them so strategy evaluation stays closed-only.
        price_fetch = _PaperPriceFetch(fetch)
        price_reader = _build_fetch_reader(armed_list, fetch=price_fetch, transport=transport, home=home)
        reader = _closed_signal_reader(
            price_reader,
            armed_list,
            clock=_run_now_seconds,
            keeps_forming=lambda: price_fetch.keeps_forming,
            home=home,
        )
        _ensure_paper_instrument_rules(home, armed_list, transport=transport)
        venue_obj = PaperVenue(
            armed.venue,
            rules_provider=_build_paper_rules_provider(home, armed.venue),
            candle_reader=price_reader,
            home=home,
            starting_cash=armed.starting_cash,
            clock=_run_now_seconds,
            timeframe_for_pair=_timeframe_for_armed(armed_list, home=home),
        )
        return (venue_obj, reader)

    reader = _build_fetch_reader(armed_list, fetch=fetch, transport=transport)

    # The kill switch alone does not refuse here: run.tick suppresses entries
    # and keeps exits and stops. The restore fence still refuses.
    armed, gate_result = _live_tick_start(home, armed_list)
    if not gate_result.ok:
        if gate_result.code == kb_live_gate.CODE_PAPER_ONLY_RELEASE:
            return PAPER_ONLY_TICK_REFUSED
        if gate_result.code == kb_live_gate.CODE_LIVE_DISABLED:
            return LIVE_TICK_REFUSED
        return f"live refused: {gate_result.code}"
    try:
        api_key, api_secret = kb_secrets.get(armed.venue)
    except (FileNotFoundError, ValueError, PermissionError):
        return f"no key stored for {armed.venue}"
    try:
        if armed.venue == "kraken":
            venue_obj = KrakenVenue(api_key, api_secret, transport)
        elif armed.venue == "coinbase":
            venue_obj = CoinbaseVenue(api_key, api_secret, transport, product_id=armed.pair)
        else:
            return f"unsupported live venue {armed.venue}"
        perms = venue_obj.check_key()
    except WithdrawCapableError:
        return f"{armed.venue}: key can withdraw; trade-only keys refused"
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        return "live tick refused"
    if perms is None or not perms.can_trade or perms.can_withdraw:
        return f"{armed.venue}: key can withdraw; trade-only keys refused"
    return (venue_obj, reader)


def _build_live_venue_for_offline(home, armed_list, *, transport):
    """Same venue contract as `venue_for_tick` for live, but no fetch reader.

    Used when `--offline-candles` is set on a live arm. Does not call fetch;
    the caller wires the offline reader into `run.tick`.
    """
    from krellbot.application import live_gate as kb_live_gate
    from krellbot.venues.base import WithdrawCapableError
    from krellbot.venues.coinbase import CoinbaseVenue
    from krellbot.venues.kraken import KrakenVenue

    armed, gate_result = _live_tick_start(home, armed_list)
    if not gate_result.ok:
        if gate_result.code == kb_live_gate.CODE_PAPER_ONLY_RELEASE:
            return PAPER_ONLY_TICK_REFUSED
        if gate_result.code == kb_live_gate.CODE_LIVE_DISABLED:
            return LIVE_TICK_REFUSED
        return f"live refused: {gate_result.code}"
    try:
        api_key, api_secret = kb_secrets.get(armed.venue)
    except (FileNotFoundError, ValueError, PermissionError):
        return f"no key stored for {armed.venue}"
    try:
        if armed.venue == "kraken":
            venue_obj = KrakenVenue(api_key, api_secret, transport)
        elif armed.venue == "coinbase":
            venue_obj = CoinbaseVenue(api_key, api_secret, transport, product_id=armed.pair)
        else:
            return f"unsupported live venue {armed.venue}"
        perms = venue_obj.check_key()
    except WithdrawCapableError:
        return f"{armed.venue}: key can withdraw; trade-only keys refused"
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        return "live tick refused"
    if perms is None or not perms.can_trade or perms.can_withdraw:
        return f"{armed.venue}: key can withdraw; trade-only keys refused"
    return venue_obj


def _record_fetch_error(
    *,
    venue: str,
    armed,
    exc_type_name: str,
    reason: str = "fetch_error",
    failure_code: str | None = None,
    metadata_refusal: str | None = None,
) -> None:
    """Append a `reason: fetch_error` tick record before exit 1.

    Only the market whose fetch failed carries the closed ``failure_code``;
    markets left unchecked by the abort (``check_incomplete``) do not. A
    closed instrument metadata code (``metadata_refusal``) raises its
    Operations alert, as a refused entry's does.
    """
    from krellbot import journal as kb_journal
    from krellbot.data.instruments import REFUSAL_CODES

    detail = {
        "reason": reason,
        "mode": armed.mode,
        "exception": exc_type_name,
        "pair": armed.pair,
    }
    if reason == "fetch_error" and failure_code in FEED_FAILURE_CODES:
        detail["failure_code"] = failure_code
    if metadata_refusal in REFUSAL_CODES:
        detail["metadata_refusal"] = metadata_refusal
    try:
        kb_journal.append(
            {
                "ts": int(_now_seconds_tick()),
                "kind": "tick",
                "venue": venue,
                "pack": armed.pack_id,
                "bar_ts": 0,
                "detail": detail,
            }
        )
    except (OSError, ValueError):
        # Tests inject journal sinks that may not validate; never let the
        # error path itself crash the CLI.
        pass


def _now_seconds_tick() -> float:
    import time

    return time.time()


def cmd_tick(args, *, fetch=None, transport=None):
    """`krellbot tick [--venue V] [--offline-candles CSV]`.

    `fetch` and `transport` are injected for tests. The defaults talk to the
    real public fetch and urllib. A fetch error is printed as the exception
    type name only, journaled, and the tick exits 1.

    With no ``--venue``, ticks every venue that has armed records in sorted
    order. The per-venue body is delegated to ``_tick_one_venue`` so the
    multi-venue and single-venue paths share one implementation.

    After the tick returns, opted-in alert notifications are delivered
    (``_deliver_alerts_after_tick``), so the scheduled tick reaches the
    operator without a workstation tab open. The exit code is the tick's.
    """
    if fetch is None:
        fetch = _public_tick_fetch if transport is None else _default_fetch
    if transport is None:
        transport = _default_transport()

    venue = None
    offline = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--venue" and i + 1 < len(args):
            venue = args[i + 1]
            i += 2
            continue
        if a == "--offline-candles" and i + 1 < len(args):
            offline = Path(args[i + 1])
            i += 2
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2
    if venue is None and offline is not None:
        print("--venue is required with --offline-candles", file=sys.stderr)
        return 2

    home = kb_paths.home()
    rc = _tick_venues(home, venue=venue, offline=offline, fetch=fetch, transport=transport)
    if venue is None and (home / "run" / "prediction-runs.enabled").is_file():
        from krellbot.application.prediction_runs import tick_scheduled_predictions

        prediction_rc = tick_scheduled_predictions(home)
        rc = rc or prediction_rc
    _deliver_alerts_after_tick(home)
    return rc


def _deliver_alerts_after_tick(home) -> None:
    """Send opted-in alert notifications once the tick has finished.

    The workstation sends them only while a tab polls Operations; this lets
    the scheduled tick send them too. Both go through
    ``notifications.maybe_notify`` and its shared, locked occurrence store,
    so each occurrence is sent once whichever process sees it first. With
    no channel enabled, alerts are not even collected. Collecting is
    read-only. Nothing here can fail the tick or change its exit code: a
    notifier is tried at most once per channel per tick and its failure is
    recorded for ``GET /api/v1/notifications/delivery``; any other failure
    is dropped and the next tick or Operations read tries again.
    """
    from krellbot import notifications as kb_notifications

    try:
        if not kb_notifications.delivery_enabled(home):
            return
        from krellbot.application import alerts as kb_alerts
        from krellbot.run import _now_seconds as _run_now_seconds

        now = int(_run_now_seconds())
        kb_notifications.maybe_notify(home, kb_alerts.collect(home, now=now), now=now)
    except Exception:
        # Delivery never fails the tick.
        return


def _tick_venues(home, *, venue, offline, fetch, transport) -> int:
    """Tick ``venue``, or every armed venue when it is None.

    A registered public paper market is ticked apart (``_tick_public_market``),
    so its failure never stops another venue's tick.
    """
    from krellbot.config import tick_records
    from krellbot.pack.venue_registry import PUBLIC_MARKETS

    if venue is None:
        venues = sorted({a.venue for a in tick_records(home) if a.venue})
        if not venues:
            print("no armed packs", flush=True)
            return 0
        rc = 0
        for v in venues:
            print(f"== tick {v} ==", flush=True)
            v_rc = (_tick_public_market if v in PUBLIC_MARKETS else _tick_one_venue)(
                home=home,
                venue=v,
                offline=None,
                fetch=fetch,
                transport=transport,
            )
            if v_rc != 0:
                rc = 1
        return rc

    return (_tick_public_market if venue in PUBLIC_MARKETS else _tick_one_venue)(
        home=home,
        venue=venue,
        offline=offline,
        fetch=fetch,
        transport=transport,
    )


def _tick_public_market(home, venue: str, *, offline: Path | None, fetch, transport) -> int:
    """Tick one registered public paper market (Hyperliquid, HollaEx): an error ends only its tick, with exit 1.

    Its runs need the market's public terms even to sell: past their day of
    use and with no refresh, a stop that fired cannot settle, so the tick
    stops. That is printed in fixed words, never the error's text or a path.
    Each of the venue's packs that did not finish journals ``check_incomplete``,
    as a failed candle read leaves the markets it did not check, so the run's
    health shows it; a metadata refusal also raises its Operations alert.
    """
    from krellbot.config import tick_records
    from krellbot.data.instruments import InstrumentMetadataError

    completed: set[tuple[str, str]] = set()
    try:
        return _tick_one_venue(
            home=home, venue=venue, offline=offline, fetch=fetch, transport=transport, completed=completed
        )
    except Exception as exc:  # one market's failure must not stop the others
        print(f"tick failed: {venue} paper check did not complete", flush=True)
        code = exc.code if isinstance(exc, InstrumentMetadataError) else None
        try:
            affected = [a for a in tick_records(home) if a.venue == venue and (a.pack_id, a.pair) not in completed]
        except Exception:  # the exit code still reports the failure
            affected = []
        for armed in affected:
            _record_fetch_error(
                venue=venue,
                armed=armed,
                exc_type_name=type(exc).__name__,
                reason="check_incomplete",
                metadata_refusal=code,
            )
        return 1


def _tick_one_venue(
    home,
    venue: str,
    *,
    offline: Path | None,
    fetch,
    transport,
    completed: set[tuple[str, str]] | None = None,
) -> int:
    """Tick one venue. The single-venue and multi-venue paths share this body.

    Before ticking, journals a ``wake_gap`` supervision record when the gap
    since the last tick for ``venue`` is at least ``TICK_STALE_SECONDS``.
    The tick itself is unchanged: it evaluates only the latest closed bar
    and outbox coids prevent a duplicate send for a bar that was already sent.
    ``completed`` gathers the ``(pack_id, pair)`` of each pack whose scheduled
    tick finished, for a caller that reports the rest after a failure.
    """
    from krellbot.config import tick_records
    from krellbot.service import supervise
    from krellbot.venues.paper import PaperVenue, PaperWalletUnreadable

    if offline is None:
        from krellbot.run import _now_seconds as _run_now_seconds

        supervise.record_wake_gap(home, venue, now=int(_run_now_seconds()))

    armed_list = [a for a in tick_records(home) if a.venue == venue]
    if not armed_list:
        print(f"no armed packs for {venue}", flush=True)
        return 0
    modes = {a.mode for a in armed_list}
    if modes != {"paper"} and modes != {"live"}:
        print("mixed paper and live arms; tick refused", flush=True)
        return 1
    armed = armed_list[0]

    # The venue's tick lock comes first: the paper wallet is loaded only once
    # it is held, so a stop raise or Close position cannot land between that
    # load and the tick's save of it. ``run.tick`` uses this lock.
    from krellbot.run.lock import TickLock

    tick_lock = TickLock(home, venue)
    if not tick_lock.acquire():
        print("another tick running", flush=True)
        return 0
    try:
        if offline is not None:
            price_reader = _build_offline_reader(offline)
            if armed.mode == "paper":
                from krellbot.run import _now_seconds as _run_now_seconds

                price_reader = _skip_runs_without_rules(price_reader, armed_list, home)
                # `--offline-candles` must not contact public metadata endpoints.
                # Journey harnesses refuse off-loopback DNS; SUIUSD still falls
                # back to labeled `default_rules`. Online ticks (no offline CSV)
                # call `_ensure_paper_instrument_rules` via `venue_for_tick`.
                # Offline CSVs may include a forming tail; signal path drops it.
                reader = _closed_signal_reader(price_reader, armed_list, clock=_run_now_seconds, home=home)
                venue_obj = PaperVenue(
                    armed.venue,
                    rules_provider=_build_paper_rules_provider(home, armed.venue),
                    candle_reader=price_reader,
                    home=home,
                    starting_cash=armed.starting_cash,
                    clock=_run_now_seconds,
                    timeframe_for_pair=_timeframe_for_armed(armed_list, home=home),
                )
                return _tick_and_summarize(home, venue, venue_obj, reader, armed.mode, tick_lock=tick_lock)
            reader = price_reader
            venue_obj = _build_live_venue_for_offline(home, armed_list, transport=transport)
            if isinstance(venue_obj, str):
                print(venue_obj, flush=True)
                return 1
            return _tick_and_summarize(home, venue, venue_obj, reader, armed.mode, tick_lock=tick_lock)

        result = venue_for_tick(home=home, armed_list=armed_list, transport=transport, fetch=fetch)
        if isinstance(result, str):
            print(result, flush=True)
            return 1
        venue_obj, reader = result
        completed = set() if completed is None else completed
        try:
            return _tick_and_summarize(
                home,
                venue,
                venue_obj,
                reader,
                armed.mode,
                on_pack_completed=lambda pack_id, pair: completed.add((pack_id, pair)),
                tick_lock=tick_lock,
            )
        except CandleFetchError as exc:
            print(exc.exc_type_name, flush=True)
            failure_code = exc.failure_code
            for affected in armed_list:
                if (affected.pack_id, affected.pair) in completed:
                    continue
                reason = "fetch_error" if exc.pair is None or affected.pair == exc.pair else "check_incomplete"
                _record_fetch_error(
                    venue=venue,
                    armed=affected,
                    exc_type_name=exc.exc_type_name,
                    reason=reason,
                    failure_code=failure_code,
                )
            return 1
    except PaperWalletUnreadable:
        print(f"tick failed: {venue} paper wallet could not be read", flush=True)
        for affected in armed_list:
            _record_fetch_error(
                venue=venue, armed=affected, exc_type_name="PaperWalletUnreadable", reason="check_incomplete"
            )
        return 1
    finally:
        tick_lock.release()


def _tick_summary_line(rec: dict, mode: str) -> str | None:
    """One plain line for a tick journal record, or None if it is not a tick or its detail is not an object."""
    d = rec.get("detail") or {}
    if rec.get("kind") != "tick" or not isinstance(d, dict):
        return None
    pair = d.get("pair") or ""
    head = f"{rec.get('venue')} {pair} {rec.get('pack')} ({mode}):"
    reason = d.get("reason")

    def qty(key: str) -> str:
        return str(d.get(key) or "0")

    if reason == "entry" and qty("entry_qty") not in ("0", "0.0"):
        return f"{head} bought {qty('entry_qty')}, protective stop resting"
    if reason == "exit" and qty("exit_qty") not in ("0", "0.0"):
        return f"{head} sold {qty('exit_qty')}"
    if qty("stop_qty") not in ("0", "0.0"):
        return f"{head} stop filled, sold {qty('stop_qty')}"
    if mode == "paper" and reason == "entry" and d.get("metadata_refusal"):
        return f"{head} entry signal, no simulated buy: instrument rules unavailable or invalid"
    owned = qty("owned_qty_after")
    if why := paper_entry_skip(d, mode):
        rest = f", holding {owned}" if owned not in ("0", "0.0") else ""
        return f"{head} entry signal, no simulated buy: {why}{rest}"
    if reason == "no_candles":
        return f"{head} no closed candle yet, nothing to do"
    if reason == "warmup":
        return f"{head} warming up indicators, no trade"
    if owned not in ("0", "0.0"):
        return f"{head} holding {owned}, stop resting"
    return f"{head} no signal, staying flat"


def _tick_and_summarize(home, venue, venue_obj, reader, mode, *, on_pack_completed=None, tick_lock=None) -> int:
    """Run the tick, then print one line per journal record it wrote.

    Those are the records appended to the journal while the tick ran
    (``_journal_records_since``), so a journal line it cannot read neither
    stops nor fails the tick. ``tick_lock`` is the venue's ``TickLock`` when
    the caller already holds it.
    """
    from krellbot.run import tick as run_tick

    ends = _journal_ends(home)
    rc = run_tick(
        venue=venue, venue_obj=venue_obj, reader=reader, on_pack_completed=on_pack_completed, tick_lock=tick_lock
    )
    for rec in _journal_records_since(home, ends):
        line = _tick_summary_line(rec, mode)
        if line:
            print(kb_sanitize.text(line, max_len=200), flush=True)
    return rc


def _journal_ends(home: Path) -> dict[Path, tuple[int, int, int] | None]:
    """Each journal file's device, inode and size, or None when they cannot be read.

    Only file metadata is read: nothing is opened or decoded, and the cost
    does not grow with the journal.
    """
    ends: dict[Path, tuple[int, int, int] | None] = {}
    for path in Path(home, "journal").glob("*.jsonl"):
        try:
            stat = path.stat()
        except OSError:
            ends[path] = None
        else:
            ends[path] = (stat.st_dev, stat.st_ino, stat.st_size)
    return ends


def _journal_records_since(home: Path, ends: dict[Path, tuple[int, int, int] | None]) -> list[dict]:
    """The journal objects appended since ``ends`` (``_journal_ends``), in journal order.

    A new file is read whole, and one that grew is read from its old end, so
    a record that was in the journal before is not read again unless an edit
    in place moved it past that end. Records are framed on byte LF only, as
    the writer frames them, and a line that is not UTF-8, not JSON, nested
    too deep to parse or not an object is skipped, as the engine's reader skips it
    (``run.reconcile._tick_records``). A file that cannot be read, whose old
    end is unknown, or that was replaced since adds nothing: what is new in
    it cannot be told.
    """
    records: list[dict] = []
    for path in sorted(Path(home, "journal").glob("*.jsonl")):
        try:
            stat = path.stat()
            start = 0
            if path in ends:
                end = ends[path]
                if end is None or end[:2] != (stat.st_dev, stat.st_ino):
                    continue
                start = end[2]
            if stat.st_size <= start:
                continue
            with path.open("rb") as stream:
                stream.seek(start)
                data = stream.read()
        except OSError:
            continue
        for line in data.split(b"\n"):
            try:
                record = json.loads(line.decode("utf-8"))
            except (ValueError, RecursionError):
                continue
            if isinstance(record, dict):
                records.append(record)
    return records


def cmd_status(args):
    """`krellbot status [--venue V]`."""
    from krellbot.run import status as run_status

    venue = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--venue" and i + 1 < len(args):
            venue = args[i + 1]
            i += 2
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2
    return run_status(venue=venue)


_JOURNAL_WINDOW_SECONDS = {"24h": 24 * 3600, "14d": 14 * 86400}
# The journal's own export list, so ``--json`` drops what web browse, the agent
# and the forward ledger drop (``cash_for_cap`` included).
_JOURNAL_SECRET_FIELDS = _EXPORT_SECRET_FIELDS


def _drop_secret_fields(record: Any) -> Any:
    """Recursively drop the journal's export fields (`key`, `secret`, `license`, `balance`, `cash_for_cap`)."""

    if isinstance(record, dict):
        return {k: _drop_secret_fields(v) for k, v in record.items() if k not in _JOURNAL_SECRET_FIELDS}
    if isinstance(record, list):
        return [_drop_secret_fields(v) for v in record]
    return record


def _read_journal_records(home: Path) -> list:
    """Return all valid journal records under `<home>/journal`, in file order.

    The writer (krellbot.journal.append) frames each record as one JSON
    object terminated by a single byte-LF. Records may legitimately contain
    U+2028/U+2029/U+0085 inside JSON string fields, so framing must split on
    the writer's real byte-LF boundaries only — never on generic Unicode
    display-line breaks, which would silently drop those records. A trailing
    carriage return (CRLF files) is part of the physical record boundary and
    is stripped, but CR inside a JSON string is preserved by json.loads.

    Decoding stays STRICT, exactly like the BASE reader this replaced: a
    journal file holding bytes that are not valid UTF-8 must still refuse
    with UnicodeDecodeError (CLI exit 1) instead of being silently coerced
    into U+FFFD replacement characters that masquerade as real records.
    """
    journal_dir = Path(home) / "journal"
    if not journal_dir.is_dir():
        return []
    records: list = []
    for path in sorted(journal_dir.glob("*.jsonl")):
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        for chunk in raw.split(b"\n"):
            line = chunk.decode("utf-8").strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            records.append(rec)
    return records


def cmd_journal(args, *, now: float | None = None):
    """`krellbot journal --tail N | --since 24h|14d [--json]`.

    `--tail` must be a positive integer; zero, negative, and non-numeric
    values exit 2. `--since` accepts `24h` or `14d` only; unknown values
    exit 2. `--json` emits one JSON object per line and drops `key`,
    `secret`, `license`, `balance` and `cash_for_cap` fields at any depth. `now` is
    injected for tests so the since-window math does not depend on
    wall-clock time.
    """
    import time

    if now is None:
        now = time.time()

    tail = 5
    since_seconds: int | None = None
    as_json = False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--tail" and i + 1 < len(args):
            try:
                tail = int(args[i + 1])
            except ValueError:
                print(f"invalid --tail: {args[i + 1]}", file=sys.stderr)
                return 2
            if tail < 1:
                print(f"invalid --tail: {args[i + 1]}", file=sys.stderr)
                return 2
            i += 2
            continue
        if a == "--since" and i + 1 < len(args):
            value = args[i + 1]
            if value not in _JOURNAL_WINDOW_SECONDS:
                print(
                    f"unsupported --since value: {value!r}; use one of 24h, 14d",
                    file=sys.stderr,
                )
                return 2
            since_seconds = _JOURNAL_WINDOW_SECONDS[value]
            i += 2
            continue
        if a == "--json":
            as_json = True
            i += 1
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2

    home = kb_paths.home()
    records = _read_journal_records(home)
    if not records:
        print("no journal", flush=True)
        return 0

    if since_seconds is not None:
        threshold = int(now) - since_seconds
        records = [r for r in records if isinstance(r.get("ts"), int) and r["ts"] >= threshold]
    else:
        records = records[-tail:]

    if not records:
        print("no journal records", flush=True)
        return 0

    for rec in records:
        if as_json:
            rec = _drop_secret_fields(rec)
        print(json.dumps(rec, sort_keys=True), flush=True)
    return 0


def _resolve_executable() -> str:
    """Resolve the absolute path of the running krellbot executable."""
    import os

    candidate = os.path.abspath(sys.argv[0] or sys.executable)
    return candidate


def cmd_service(args):
    """`krellbot service install|uninstall [--dry-run] [--root PATH]`.

    `krellbot service heartbeat` is the scheduler's 15-minute check
    (plumbing); see ``cmd_service_heartbeat``. `krellbot service run
    --container` is the scheduler loop for a container, which has no OS
    scheduler (plumbing); see ``krellbot.service.container``.
    """
    from krellbot import service as kb_service

    if not args:
        print(
            "usage: krellbot service install|uninstall [--dry-run] [--root PATH]",
            file=sys.stderr,
        )
        return 2
    sub = args[0]
    if sub == "heartbeat":
        if len(args) > 1:
            print("usage: krellbot service heartbeat", file=sys.stderr)
            return 2
        return cmd_service_heartbeat(home=kb_paths.home())
    if sub == "run":
        from krellbot.service import container as kb_container

        return kb_container.main(args[1:])
    dry_run = False
    write_root: Path | None = None
    executable: str | None = None
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--dry-run":
            dry_run = True
            i += 1
            continue
        if a == "--root" and i + 1 < len(args):
            write_root = Path(args[i + 1])
            i += 2
            continue
        if a == "--executable" and i + 1 < len(args):
            executable = args[i + 1]
            i += 2
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2

    if sub == "install":
        if write_root is None and not dry_run:
            write_root = Path.home()
        return kb_service.install(
            executable=executable or _resolve_executable(),
            home=kb_paths.home(),
            write_root=write_root,
            dry_run=dry_run,
        )
    if sub == "uninstall":
        from krellbot.service import supervise

        if write_root is None:
            write_root = Path.home()
        rc = kb_service.uninstall(home=kb_paths.home(), write_root=write_root)
        if rc == 0:
            # The web scheduler install also wrote the heartbeat units.
            supervise.uninstall_heartbeat_units(write_root)
        return rc
    if sub == "status":
        return cmd_service_status(home=kb_paths.home(), write_root=write_root)
    print(f"unknown service subcommand: {sub}", file=sys.stderr)
    return 2


def cmd_service_heartbeat(*, home: Path) -> int:
    """`krellbot service heartbeat`: the scheduler's 15-minute check (plumbing).

    Its own scheduler units fire it, independently of the tick, so a tick
    that never runs is still reported. ``supervise.check_heartbeat`` reads
    only scheduler and journal state and sends ``scheduler_stale`` and
    ``tick_failure`` to the opted-in channels. It never fetches candles,
    builds venues, reads keys or ticks; ``main`` dispatches it before the
    legacy key migration for that reason.

    Exits 0 after a check, whatever the notifiers did: a notifier failure is
    recorded for ``GET /api/v1/notifications/delivery``. Any other failure
    prints only its exception type and exits 1.
    """
    from krellbot.service import supervise

    try:
        supervise.check_heartbeat(home, now=int(_now_seconds_tick()))
    except Exception as exc:
        print(f"heartbeat check failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    return 0


def cmd_service_status(*, home: Path, write_root: Path | None) -> int:
    """`krellbot service status [--root PATH]`.

    Emits one JSON object on stdout (sorted keys, no trailing newline
    required) and returns 0. Writes nothing to disk. A home without an
    owner file yields ``owner: null`` and ``owner_present: false``.
    """
    from krellbot import doctor as kb_doctor
    from krellbot.service import owner_path as _owner_path
    from krellbot.service import supervise

    if write_root is None:
        write_root = Path.home()

    installed = kb_doctor._service_installed(write_root)
    owner_present = _owner_path(home).exists()
    owner_record = supervise.resolve_owner(home)
    now = int(_now_seconds_tick())
    last_tick_age_s = kb_doctor._last_tick_age(home, now)
    last_tick_stale = last_tick_age_s is None or last_tick_age_s >= kb_doctor.TICK_STALE_SECONDS
    last_wake_gap_s = supervise.latest_wake_gap(home)
    home_matches_owner = False
    if owner_record is not None:
        owner_home = owner_record.get("krellbot_home")
        home_matches_owner = owner_home is not None and owner_home == str(home)

    body = {
        "schema_version": "1",
        "installed": installed,
        "owner_present": owner_present,
        "owner": owner_record,
        "krellbot_home": str(home),
        "home_matches_owner": home_matches_owner,
        "last_tick_age_s": last_tick_age_s,
        "last_tick_stale": last_tick_stale,
        "last_wake_gap_s": last_wake_gap_s,
    }
    print(json.dumps(body, sort_keys=True), flush=True)
    return 0


def _kraken_time_source() -> int:
    """Read the public Kraken Time endpoint. Returns unixtime seconds.

    Raises on any network or parse failure. Caller (`cmd_doctor`) catches the
    error so doctor reports `clock not checked` instead of crashing.
    """
    import urllib.error
    import urllib.request

    req = urllib.request.Request(
        "https://api.kraken.com/0/public/Time",
        headers={"user-agent": "krellbot/0.1"},
    )
    from krellbot.tls import urlopen

    with urlopen(req, timeout=10) as res:
        body = res.read().decode("utf-8")
    payload = json.loads(body)
    return int(payload["result"]["unixtime"])


def cmd_doctor(args):
    """`krellbot doctor [--json]`.

    Wires the Kraken public Time endpoint as the clock source. Tests bypass
    this command and call `krellbot.doctor.run` directly with a fake source
    to prove zero socket calls.
    """
    from krellbot import doctor as kb_doctor

    as_json = False
    skip_clock = False
    for a in args:
        if a == "--json":
            as_json = True
            continue
        if a == "--skip-clock":
            skip_clock = True
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2

    if skip_clock:
        time_source: Any = None
    else:

        def time_source() -> int:
            return _kraken_time_source()

    rc, body = kb_doctor.run(
        home=kb_paths.home(),
        write_root=Path.home(),
        time_source=time_source,
        as_json=as_json,
    )
    print(body)
    return rc


def cmd_workstation(args):
    """`krellbot workstation [--port N] [--dist PATH] [--open]`.

    Bind the FastAPI workstation shell to 127.0.0.1 on a random port
    (or the given ``--port``). Print the URL with no token; the bootstrap
    token is delivered via the ``<meta name="krellbot-bootstrap">`` tag
    the static layer injects at response time. With ``--open``, hand the
    URL to the default browser once. SIGINT/SIGTERM stop the server and
    return 0. The server never accepts a non-loopback Host header and
    never opens a socket to a venue.

    The launcher refuses up front when the resolved ``dist`` directory has
    no ``index.html``: a bare checkout (or a missing build) must not bind
    a loopback socket and serve ``404 {"code":"shell_not_built"}`` while
    the operator stares at a dead page. The refusal prints one stderr
    line containing ``--dist`` and ``npm --prefix frontend run build``
    and exits 2 without binding. ``_resolve_dist_dir`` is reused so an
    explicit ``--dist`` pointing at a directory without ``index.html``
    is refused the same way.

    Unknown arguments, including ``--host``, exit 2 and do not start a
    server. A non-integer ``--port`` exits 2. ``--open`` is the only path
    that imports ``webbrowser``.
    """
    import signal

    from krellbot.api.app import _resolve_dist_dir
    from krellbot.api.serve import WorkstationServer

    port = 0
    dist_dir: Path | None = None
    tailscale_origin: str | None = None
    tailscale_user: str | None = None
    do_open = False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--port" and i + 1 < len(args):
            try:
                port = int(args[i + 1])
            except ValueError:
                print(f"invalid --port: {args[i + 1]}", file=sys.stderr)
                return 2
            i += 2
            continue
        if a == "--tailscale-origin" and i + 1 < len(args):
            tailscale_origin = args[i + 1]
            i += 2
            continue
        if a == "--tailscale-user" and i + 1 < len(args):
            tailscale_user = args[i + 1]
            i += 2
            continue
        if a == "--dist" and i + 1 < len(args):
            dist_dir = Path(args[i + 1])
            i += 2
            continue
        if a == "--open":
            do_open = True
            i += 1
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2

    resolved = _resolve_dist_dir(dist_dir)
    if not (resolved / "index.html").is_file():
        print(
            f"workstation shell is not built: {resolved}/index.html is missing. "
            f'Run "npm --prefix frontend ci --include=dev && '
            f'npm --prefix frontend run build" or pass --dist PATH.',
            file=sys.stderr,
            flush=True,
        )
        return 2

    try:
        server = WorkstationServer(
            home=kb_paths.home(),
            port=port,
            dist_dir=dist_dir,
            tailscale_origin=tailscale_origin,
            tailscale_user=tailscale_user,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    server.start()

    # The desktop browser may take time to open. The server is already ready.
    print(f"Workstation running at {server.url}", file=sys.stdout if sys.stdout is not None else sys.stderr, flush=True)
    if do_open:
        try:
            import webbrowser

            opened = webbrowser.open(server.url)
        except Exception:  # A browser handler failure must not close the local workstation.
            opened = False
        if not opened:
            print(
                f"Krellbot could not open your browser automatically. Open {server.url} in your browser "
                "and keep this window open while you use Krellbot.",
                file=sys.stderr,
                flush=True,
            )

    stopped = threading.Event()

    def _on_signal(signum: int, frame: Any) -> None:
        stopped.set()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _on_signal)

    try:
        # Keep Windows console signals responsive while waiting for stop.
        while not stopped.wait(timeout=0.2):
            pass
    finally:
        server.stop()
        print("Stopped.")
    return 0


# ---- community -------------------------------------------------------------


class _UrllibGetTransport:
    """Default transport for `community install`. Tests inject their own."""

    def __init__(self, *, timeout: float = 20.0) -> None:
        self._timeout = timeout

    def get(self, url: str) -> bytes:
        req = urllib.request.Request(url, headers={"user-agent": "krellbot/0.1"})
        from krellbot.tls import urlopen

        with urlopen(req, timeout=self._timeout) as res:
            return res.read()


def cmd_community(args):
    """`krellbot community list | install <id>`."""
    from krellbot import community as kb_community

    if not args:
        print("usage: krellbot community list | install <id>", file=sys.stderr)
        return 2
    sub = args[0]
    if sub == "list":
        return _cmd_community_list(kb_community.list_installed(kb_paths.home()))
    if sub == "install" and len(args) == 2:
        return _cmd_community_install(args[1], transport=_UrllibGetTransport())
    print("usage: krellbot community list | install <id>", file=sys.stderr)
    return 2


def _cmd_community_list(items):
    if not items:
        print("No community packs installed.")
        print("Install with: krellbot community install <id>")
        return 0
    print("Community packs installed.")
    print()
    for _path, data in items:
        _print_dsl_pack(data)
        print(f"  {COMMUNITY_BANNER}")
        print()
    return 0


def _cmd_community_install(pack_id, *, transport):
    from krellbot import community as kb_community

    try:
        path = kb_community.install(pack_id, transport=transport, home=kb_paths.home())
    except kb_community.ForeignUrlError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except kb_community.IndexError_ as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except kb_community.InstallPayloadError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, urllib.error.URLError) as exc:
        print(f"install failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"installed {pack_id} to {path}")
    return 0


# ---- telemetry -------------------------------------------------------------


def cmd_telemetry(args):
    """`krellbot telemetry enable | disable | show`.

    `enable` prints one example payload and only persists the install when
    the operator types `y` on stdin. `disable` flips it off. `show` prints
    the stored record without sending.
    """
    from krellbot import telemetry as kb_telemetry

    if not args:
        print("usage: krellbot telemetry enable | disable | show", file=sys.stderr)
        return 2
    sub = args[0]
    if sub == "enable":
        if kb_telemetry.enable(kb_paths.home()):
            print("telemetry enabled")
            return 0
        print("telemetry not enabled")
        return 0
    if sub == "disable":
        kb_telemetry.disable(kb_paths.home())
        print("telemetry disabled")
        return 0
    if sub == "show":
        kb_telemetry.show(kb_paths.home())
        return 0
    print("usage: krellbot telemetry enable | disable | show", file=sys.stderr)
    return 2


# ---- mcp -------------------------------------------------------------------


def cmd_mcp(args):
    """`krellbot mcp`: serve the agent tools to a local MCP client over stdio.

    Plumbing an MCP client launches (docs/mcp.md), not a user feature. It
    binds the current home and reads no keys. While it serves, stdout carries
    protocol frames only, so help and errors go to stderr.
    """
    if args and args[0] in {"-h", "--help", "help"}:
        print(
            "usage: krellbot mcp  (an MCP client launches this and talks to it over stdio; see docs/mcp.md)",
            file=sys.stderr,
        )
        return 0
    if args:
        print(f"Unknown argument: {args[0]}", file=sys.stderr)
        return 2
    from krellbot.mcp import stdio as kb_mcp_stdio

    return kb_mcp_stdio.run_stdio(kb_paths.home())


def _resolve_backup_home() -> Path:
    """Resolve ``KRELLBOT_HOME`` (or ``~/.krellbot``) without creating the directory.

    ``paths.home()`` creates the directory; ``backup restore`` must read the
    environment variable the same way but skip the mkdir so a fresh restore
    into a non-existent home actually creates it for the first time.
    """
    import os as _os

    base = _os.environ.get("KRELLBOT_HOME")
    if base:
        return Path(base)
    return Path.home() / ".krellbot"


def cmd_backup(args):
    """`krellbot backup create --out PATH | backup restore --from PATH`.

    `create` snapshots ``KRELLBOT_HOME`` (the current home, created if
    missing — this is the snapshot path). `restore` reads ``KRELLBOT_HOME``
    without creating it and restores the archive there. Both respect
    ``BackupError`` codes and translate to exit codes 1 (refusal) and 2
    (usage).
    """
    import time as _time

    from krellbot.storage import home_backup

    if not args:
        print("usage: krellbot backup create --out PATH | restore --from PATH", file=sys.stderr)
        return 2
    sub = args[0]
    out_path: Path | None = None
    from_path: Path | None = None
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--out" and i + 1 < len(args):
            out_path = Path(args[i + 1])
            i += 2
            continue
        if a == "--from" and i + 1 < len(args):
            from_path = Path(args[i + 1])
            i += 2
            continue
        print(f"Unknown argument: {a}", file=sys.stderr)
        return 2

    if sub == "create":
        if out_path is None:
            print("--out is required", file=sys.stderr)
            return 2
        try:
            manifest = home_backup.create(
                kb_paths.home(),
                out_path,
                now=int(_time.time()),
            )
        except home_backup.BackupError as exc:
            print(f"backup refused: {exc.code}", file=sys.stderr)
            return 1
        files = manifest.get("files", [])
        ops_rows = manifest.get("ops_rows")
        print(
            f"backup written: {out_path} ({len(files)} files, ops_rows {ops_rows})",
            flush=True,
        )
        return 0

    if sub == "restore":
        if from_path is None:
            print("--from is required", file=sys.stderr)
            return 2
        target = _resolve_backup_home()
        try:
            manifest = home_backup.restore(from_path, target)
        except home_backup.BackupError as exc:
            print(f"backup refused: {exc.code}", file=sys.stderr)
            return 1
        files = manifest.get("files", [])
        print(f"restored {len(files)} files into {target}", flush=True)
        return 0

    print(f"unknown backup subcommand: {sub}", file=sys.stderr)
    return 2


def main(argv):
    if len(argv) >= 2 and argv[1] == "--version":
        from krellbot import __version__

        print(__version__)
        return 0
    if len(argv) == 2 and argv[1] == "--live-capability":
        # Installer plumbing: whether this build can manage a home's live
        # state (``storage.live_marker``). Reads and writes nothing.
        from krellbot.storage import live_marker

        print(live_marker.release_capability())
        return 0
    if len(argv) < 2 or argv[1] in {"-h", "--help", "help"}:
        return usage()
    if argv[1] == "tradingview-send":
        from krellbot.tradingview_sender import run

        return run() if len(argv) == 2 else usage()
    if argv[1] == "uninstall":
        # Thin honesty pointer only — before migrate, and never a product
        # uninstall that deletes install paths or $KRELLBOT_HOME.
        return cmd_uninstall_help()
    if argv[1] == "backup" and len(argv) >= 2:
        return cmd_backup(argv[2:])
    if argv[1] == "operations-webhook":
        from krellbot.api.operations_webhook import serve

        return serve(_resolve_backup_home(), argv[2:])
    if argv[1:3] == ["service", "heartbeat"]:
        # The scheduler's heartbeat check reads no keys, so it runs before
        # the legacy key migration below.
        return cmd_service(argv[2:])
    if argv[1] == "mcp":
        # The MCP server reads no keys, so it starts before the legacy key
        # migration below, which touches the keyring.
        return cmd_mcp(argv[2:])
    try:
        kb_secrets.migrate_legacy()
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        print(f"Could not migrate legacy state: {type(exc).__name__}.", file=sys.stderr)
        return 1
    cmd = argv[1]
    if cmd in {"list", "ls"} and len(argv) == 2:
        return cmd_list()
    if cmd == "show" and len(argv) == 3:
        return cmd_show(argv[2])
    if cmd == "search" and len(argv) == 3:
        return cmd_search(argv[2])
    if cmd == "setup" and len(argv) == 3:
        return cmd_setup(argv[2])
    if cmd == "setup-kraken" and len(argv) == 3:
        return cmd_setup_kraken(argv[2])
    if cmd == "run" and len(argv) == 3:
        return cmd_run(argv[2])
    if cmd == "lint" and len(argv) == 3:
        return cmd_lint(argv[2])
    if cmd == "keys" and len(argv) >= 4 and argv[2] == "check":
        from krellbot.cli_keys import cmd_keys_check

        return cmd_keys_check(argv[3:])
    if cmd == "keys" and len(argv) >= 4 and argv[2] == "add":
        return cmd_keys_add(argv[3:])
    if cmd == "backtest" and len(argv) >= 3:
        return cmd_backtest(argv[2:])
    if cmd == "data" and len(argv) >= 4 and argv[2] == "import" and argv[3] == "kraken-ohlcvt":
        return cmd_data_import_kraken_ohlcvt(argv[4:])
    if cmd == "arm" and len(argv) >= 3:
        return cmd_arm(argv[2:])
    if cmd == "disarm" and len(argv) >= 2:
        return cmd_disarm(argv[2:])
    if cmd == "stop" and len(argv) >= 2:
        return cmd_stop(argv[2:])
    if cmd == "tick" and len(argv) >= 2:
        return cmd_tick(argv[2:])
    if cmd == "status" and len(argv) >= 2:
        return cmd_status(argv[2:])
    if cmd == "journal" and len(argv) >= 2:
        return cmd_journal(argv[2:])
    if cmd == "service" and len(argv) >= 3:
        return cmd_service(argv[2:])
    if cmd == "doctor" and len(argv) >= 2:
        return cmd_doctor(argv[2:])
    if cmd in {"workstation", "ui"} and len(argv) >= 2:
        # ``ui`` is a stable alias for ``workstation`` so site-install
        # wrappers that still invoke ``krellbot ui --open`` open the
        # loopback shell. There is no separate ``cmd_ui`` and no
        # legacy dashboard path.
        return cmd_workstation(argv[2:])
    if cmd == "community" and len(argv) >= 2:
        return cmd_community(argv[2:])
    if cmd == "telemetry" and len(argv) >= 2:
        return cmd_telemetry(argv[2:])
    return usage()


def entry():
    raise SystemExit(main(sys.argv))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
