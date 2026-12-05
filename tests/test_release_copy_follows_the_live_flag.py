"""What the screens and API answers say about live trading follows the flag.

Every release-wide paper-only claim comes from ``release_policy``. While
``PAPER_ONLY_RELEASE`` is True nothing visible changes. Once the owner flips
it (simulated here with the ``live_capable_release`` fixture, never by
editing the flag), no API answer says paper-only and the release's own words
carry the live risk disclosure and the site's risk page.

The workstation screens learn the flag from those answers. Their release
sentences live in ``frontend/src/release/``, in a paper-only set (today's
copy) and a live set; the scan below keeps any other source file from
growing a paper-only claim of its own. Rendering under each flag is pinned
by ``frontend/src/release/ReleaseCopyFollowsFlag.test.tsx``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from krellbot import __version__, release_policy
from krellbot.storage import home_backup
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call

REPO = Path(__file__).resolve().parents[1]
FRONTEND_SRC = REPO / "frontend" / "src"
RELEASE_COPY = FRONTEND_SRC / "release" / "releaseCopy.ts"
INSTALLERS = REPO / "scripts" / "installers"

RISK_URL = "https://krellbot.dev/risk"

PAPER_ONLY_TODAY = (
    f"v{__version__} is a paper-only release: live order send is disabled regardless of "
    "environment, stored keys, or authorization. This is temporary; an "
    "owner-approved code change can re-enable live trading."
)

PAPER_ONLY = re.compile(r"(?<![\w-])paper[- ]only(?![\w-])", re.IGNORECASE)

# Release-wide claims a screen may only make through the release module.
RELEASE_CLAIMS = (
    PAPER_ONLY,
    re.compile(r"\bthis release\b", re.IGNORECASE),
    re.compile(r"\blive trading unavailable\b", re.IGNORECASE),
    re.compile(r"\blive trading (?:is |stays )?(?:disabled|off)\b", re.IGNORECASE),
)

# Facts about one run, one venue or one panel, true under either flag.
KEPT_FACTS: dict[str, tuple[str, ...]] = {
    # The capital panel covers spot paper runs only.
    "features/paper/CapitalCommitmentsPanel.tsx": ("Spot paper only",),
    # Binance has no live path in any release.
    "features/operations/LiveAuthorizationPanel.tsx": ("Binance is paper-only",),
    "features/deployments/LivePreflight.tsx": ("Paper only: not qualified for live trading",),
    # The run the wizard started is a paper run.
    "features/onboarding/FirstRunWizard.tsx": ("(paper only — not live trading)",),
    "shell/AppHome.tsx": ("Paper only on this computer — pretend money, no real orders.",),
    # A run's status word.
    "features/onboarding/FirstRunCoach.tsx": ("Armed, waiting, or paper-only",),
}


# ---- the release's own words ---------------------------------------------


def test_release_message_is_todays_paper_only_copy_while_the_flag_holds() -> None:
    assert release_policy.PAPER_ONLY_RELEASE is True
    assert release_policy.paper_only_message() == PAPER_ONLY_TODAY


def test_release_message_is_the_live_risk_disclosure_once_the_flag_is_flipped(
    live_capable_release,
) -> None:
    message = release_policy.paper_only_message()
    assert not PAPER_ONLY.search(message), message
    assert f"v{__version__}" in message
    assert "real orders" in message
    assert "lose money" in message
    assert message.rstrip().endswith(RISK_URL), message


# ---- API answers ------------------------------------------------------------


def _session(app, token: str) -> tuple[str, str]:
    csrf = _bootstrap_and_get_csrf(app, token)
    assert csrf, csrf
    return next(iter(app.state.krellbot.sessions.keys())), csrf


def _headers(session_value: str, csrf: str | None = None) -> list[tuple[str, str]]:
    headers = [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("Cookie", f"krellbot_session={session_value}"),
    ]
    if csrf is not None:
        headers.append(("X-Krellbot-CSRF", csrf))
    return headers


def _get(app, path: str, session_value: str) -> dict:
    status, _h, body, _c = asgi_call(app, method="GET", path=path, headers=_headers(session_value))
    assert status == 200, (path, status, body)
    return json.loads(body)


def _post_restore(app, archive: bytes, session_value: str, csrf: str) -> tuple[int, dict]:
    headers = _headers(session_value, csrf) + [
        ("Content-Type", "application/gzip"),
        ("Content-Length", str(len(archive))),
    ]
    status, _h, body, _c = asgi_call(app, method="POST", path="/api/v1/home/restore", headers=headers, body=archive)
    return status, json.loads(body)


def _archive(tmp_path: Path) -> bytes:
    source = tmp_path / "source-home"
    (source / "packs").mkdir(parents=True)
    (source / "packs" / "note.txt").write_text("restore-me\n", encoding="utf-8")
    archive = tmp_path / "home.tar.gz"
    home_backup.create(source, archive, now=1_700_000_400)
    return archive.read_bytes()


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def _paper_only_claims(answer: dict) -> list[str]:
    return [s for s in _strings(answer) if PAPER_ONLY.search(s)]


def test_trust_and_live_authorization_say_paper_only_while_the_flag_holds(home: Path) -> None:
    app = _build_app(home, bootstrap_token="boot-release-copy-paper")
    session_value, _csrf = _session(app, "boot-release-copy-paper")

    trust = _get(app, "/api/v1/trust", session_value)
    assert trust["paper_only_release"] is True
    assert trust["release_policy"] == "paper_only"
    assert trust["release_policy_message"] == PAPER_ONLY_TODAY

    auth = _get(app, "/api/v1/operations/live-authorization", session_value)
    assert auth["release_policy"] == "paper_only"
    assert auth["release_policy_message"] == PAPER_ONLY_TODAY


def test_no_api_answer_says_paper_only_once_the_flag_is_flipped(
    home: Path, tmp_path: Path, live_capable_release
) -> None:
    app = _build_app(home, bootstrap_token="boot-release-copy-live")
    session_value, _csrf = _session(app, "boot-release-copy-live")

    trust = _get(app, "/api/v1/trust", session_value)
    assert trust["paper_only_release"] is False
    assert trust["release_policy"] == "live_allowed"
    assert trust["release_policy_message"] == release_policy.paper_only_message()
    assert RISK_URL in trust["release_policy_message"]

    auth = _get(app, "/api/v1/operations/live-authorization", session_value)
    assert auth["release_policy"] == "live_allowed"
    assert RISK_URL in (auth["release_policy_message"] or "")

    operations = _get(app, "/api/v1/operations", session_value)
    assert operations["live"]["release_policy"] == "live_allowed"

    for path, answer in (
        ("/api/v1/trust", trust),
        ("/api/v1/operations/live-authorization", auth),
        ("/api/v1/operations", operations),
    ):
        assert _paper_only_claims(answer) == [], path


def test_home_restore_answers_follow_the_flag(home: Path, tmp_path: Path, monkeypatch) -> None:
    (home / "packs").mkdir(parents=True, exist_ok=True)
    (home / "packs" / "keep-me.txt").write_text("still-here\n", encoding="utf-8")
    app = _build_app(home, bootstrap_token="boot-release-copy-restore")
    session_value, csrf = _session(app, "boot-release-copy-restore")
    archive = _archive(tmp_path)

    status, paper_refusal = _post_restore(app, archive, session_value, csrf)
    assert status == 409, paper_refusal
    assert "this paper-only release is never live-ready" in paper_refusal["message"]

    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", False)
    status, live_refusal = _post_restore(app, archive, session_value, csrf)
    assert status == 409, live_refusal
    assert live_refusal["paper_only_release"] is False
    assert live_refusal["live_ready"] is False
    assert _paper_only_claims(live_refusal) == []
    assert "not live-ready until you release them" in live_refusal["message"]

    empty = tmp_path / "empty-target"
    empty.mkdir()
    app.state.krellbot.home = empty
    status, restored = _post_restore(app, archive, session_value, csrf)
    assert status == 200, restored
    assert restored["fence_engaged"] is True
    assert restored["live_ready"] is False
    assert _paper_only_claims(restored) == []


# ---- the workstation screens -----------------------------------------------

_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_JSX_COMMENT = re.compile(r"\{\s*/\*.*?\*/\s*\}", re.DOTALL)


def _visible_source(text: str) -> str:
    """The file with comments dropped and whitespace collapsed, as JSX shows it."""
    text = _JSX_COMMENT.sub(" ", text)
    text = _BLOCK_COMMENT.sub(" ", text)
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("//")]
    return re.sub(r"\s+", " ", " ".join(lines))


def _screen_sources() -> list[Path]:
    sources = []
    for path in sorted(FRONTEND_SRC.rglob("*")):
        if path.suffix not in {".ts", ".tsx"} or not path.is_file():
            continue
        rel = path.relative_to(FRONTEND_SRC)
        if rel.parts[0] in {"release", "test"} or ".test." in path.name or path.name.endswith(".d.ts"):
            continue
        sources.append(path)
    return sources


def test_screens_make_no_release_claim_of_their_own() -> None:
    sources = _screen_sources()
    assert len(sources) > 100, "frontend sources not found"
    found: list[str] = []
    for path in sources:
        rel = path.relative_to(FRONTEND_SRC).as_posix()
        visible = _visible_source(path.read_text(encoding="utf-8"))
        for fact in KEPT_FACTS.get(rel, ()):
            assert fact in visible, f"{rel}: kept fact moved or changed: {fact!r}"
            visible = visible.replace(fact, " ")
        for claim in RELEASE_CLAIMS:
            for match in claim.finditer(visible):
                start = max(0, match.start() - 60)
                found.append(f"{rel}: …{visible[start : match.end() + 60]}…")
    assert found == [], "release claims outside frontend/src/release/:\n" + "\n".join(found)


def _copy_set(source: str, name: str) -> str:
    match = re.search(rf"const {name}: ReleaseCopy = \{{(.*?)\n\}};", source, re.DOTALL)
    assert match, name
    return match.group(1)


def test_the_release_module_holds_both_sets_and_the_risk_page() -> None:
    source = RELEASE_COPY.read_text(encoding="utf-8")
    assert 'export const SITE_ORIGIN = "https://krellbot.dev";' in source
    assert "export const LIVE_RISK_URL = `${SITE_ORIGIN}/risk`;" in source
    assert RISK_URL.startswith("https://krellbot.dev/")

    keys_type = re.search(r"export type ReleaseCopy = \{(.*?)\n\};", source, re.DOTALL)
    assert keys_type
    keys = re.findall(r"^\s+(\w+): string;", keys_type.group(1), re.MULTILINE)
    assert len(keys) >= 20, keys

    paper_set = _copy_set(source, "PAPER_ONLY_COPY")
    live_set = _copy_set(source, "LIVE_COPY")
    for key in keys:
        assert re.search(rf"^\s+{key}:", paper_set, re.MULTILINE), f"paper-only set lacks {key}"
        assert re.search(rf"^\s+{key}:", live_set, re.MULTILINE), f"live set lacks {key}"

    live_visible = _visible_source(live_set)
    for claim in RELEASE_CLAIMS:
        assert not claim.search(live_visible), (claim.pattern, live_visible)

    # Today's copy, word for word, in the paper-only set.
    for sentence in (
        "Live trading is disabled in this paper-only release.",
        "Live trading unavailable",
        "This release is paper-only. Strategies simulate on your computer with pretend funds",
        "Local preview only — live trading unavailable.",
    ):
        assert sentence in _visible_source(paper_set), sentence


# ---- installer notes -------------------------------------------------------


@pytest.mark.parametrize(
    "name", sorted(p.name for p in INSTALLERS.iterdir() if p.is_file()) if INSTALLERS.is_dir() else []
)
def test_installer_notes_make_no_release_claim(name: str) -> None:
    text = (INSTALLERS / name).read_text(encoding="utf-8", errors="replace")
    for claim in RELEASE_CLAIMS:
        assert not claim.search(text), (name, claim.pattern)
