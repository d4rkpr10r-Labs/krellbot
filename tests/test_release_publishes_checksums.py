"""A release publishes each ZIP's SHA-256 manifest and signing status beside it.

The same file pins what makes a published checksum mean something: every
release action pinned to a full commit SHA, dependencies installed exactly as
``uv.lock`` pins them, the freeze on Python 3.13 (which CI tests), and a
normal release only on the ``ga`` channel with every platform signed.

Nothing here runs a workflow or touches the network. The publish step's script
runs under bash with ``gh`` stubbed and the real notes helper checking fixture
archives. The restricted-channel tests reuse the workflow reader below.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from scripts.ci_release_notes_from_signing_status import build_notes
from scripts.ci_verify_frozen_archive import NATIVE_TARGETS, VERIFIED_SIGNATURE

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release-frozen.yml"
COMMIT = "c" * 40


def workflow_text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def mutate(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"mutation target must occur exactly once: {old!r}"
    return text.replace(old, new)


# ---------------------------------------------------------------------------
# Reading release-frozen.yml, which keeps one layout: jobs at two spaces,
# steps at six ("- "), step keys at eight and block values deeper.
# ---------------------------------------------------------------------------


def keys(body: str, indent: int) -> dict[str, str]:
    """The keys at ``indent`` spaces, each with its inline value or the block below it."""

    found = {}
    pattern = rf"^ {{{indent}}}([\w-]+):[ ]?(.*)\n((?:[ ]{{{indent + 1},}}.*\n|[ \t]*\n)*)"
    for key, inline, block in re.findall(pattern, body + "\n", re.MULTILINE):
        if inline[:1] in ("'", '"'):
            found[key] = inline[1:-1]
        elif (inline := re.sub(r"\s+#.*", "", inline)) in ("", "|", ">-"):
            found[key] = " ".join(block.split()) if inline == ">-" else textwrap.dedent(block)
        else:
            found[key] = inline
    return found


def jobs(text: str) -> dict[str, str]:
    parts = re.split(r"^  ([\w-]+):\n", text.split("\njobs:\n", 1)[1], flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2]))


def steps(job: str) -> list[dict[str, str]]:
    body = job.split("\n    steps:\n", 1)[1]
    return [keys(" " * 8 + chunk, 8) for chunk in re.split(r"^      - ", body, flags=re.MULTILINE)[1:]]


def step_named(text: str, job: str, name: str) -> dict[str, str]:
    matches = [step for step in steps(jobs(text)[job]) if step.get("name") == name]
    assert len(matches) == 1, f"expected one {job} step named {name!r}, found {len(matches)}"
    return matches[0]


# ---------------------------------------------------------------------------
# GitHub expressions, translated to Python, to work out what a run takes
# ---------------------------------------------------------------------------


class _Text(str):
    """A string that compares as GitHub expressions compare strings: ignoring case."""

    def __eq__(self, other: object) -> bool:
        return isinstance(other, str) and self.casefold() == other.casefold()

    def __ne__(self, other: object) -> bool:
        return not self == other

    __hash__ = str.__hash__


class _Context(dict):
    def __getattr__(self, key: str):
        value = self.get(key)
        return _Context(value) if isinstance(value, dict) else _Text(value) if isinstance(value, str) else value


_FUNCTIONS = {
    "always": lambda: True,
    "startsWith": lambda text, prefix: str(text or "").casefold().startswith(prefix.casefold()),
    "contains": lambda items, item: any(_Text(entry) == item for entry in items),
    "fromJSON": json.loads,
}
_OPERATORS = {"&&": " and ", "||": " or ", "!": " not "}


def evaluate(expression: str, context: dict):
    """Evaluate the expression forms this workflow uses: literals, ==, !=, &&, ||, !, calls.

    ``!`` never precedes a comparison here, so Python's looser ``not`` agrees with GitHub.
    """

    expression = expression.strip().removeprefix("${{").removesuffix("}}")
    code = re.sub(
        r"'(?:[^']|'')*'|&&|\|\||!(?!=)",
        lambda match: _OPERATORS.get(match[0]) or f"_Text({match[0][1:-1].replace(chr(39) * 2, chr(39))!r})",
        expression,
    )
    names = {"true": True, "false": False, "null": None, **{key: _Context(value) for key, value in context.items()}}
    return eval(code, {"__builtins__": {}, "_Text": _Text, **_FUNCTIONS}, names)


def render(value: str, context: dict) -> str:
    def one(match: re.Match) -> str:
        result = evaluate(match[1], context)
        return "" if result is None else str(result).lower() if isinstance(result, bool) else str(result)

    return re.sub(r"\$\{\{(.*?)\}\}", one, value)


SIGNING_REQUESTED = {"signing": {"outputs": {"requested": "true"}}}


def simulate(text: str, *, event: str, ref: str, inputs=None, variables=None) -> dict[str, list]:
    """For each job a run takes: each matrix leg with the steps it runs, every step succeeding."""

    base = {
        "github": {"event_name": event, "ref": ref, "ref_name": ref.rsplit("/", 1)[-1], "sha": COMMIT},
        "inputs": inputs or {},
        "vars": variables or {},
    }
    workflow_env = {key: render(value, base) for key, value in keys(keys(text, 0)["env"], 0).items()}
    taken: dict[str, list] = {}
    for name, job in jobs(text).items():
        settings = keys(job, 4)
        if settings.get("needs", name) not in (name, *taken):  # each job here needs at most one other
            continue
        if "if" in settings and not evaluate(settings["if"], base):
            continue
        strategy = settings.get("strategy", "")
        legs = [
            {
                key: {"true": True, "false": False}.get(value, value)
                for key, value in re.findall(r"([\w-]+): (\S+)", leg)
            }
            for leg in re.split(r"^\s*- ", strategy, flags=re.MULTILINE)[1:]
        ]
        taken[name] = []
        for leg in legs or [{}]:
            context = {**base, "matrix": leg, "steps": SIGNING_REQUESTED}
            job_env = {key: render(value, context) for key, value in keys(settings.get("env", ""), 0).items()}
            context["env"] = {**workflow_env, **job_env}
            taken[name].append(
                (leg, [step for step in steps(job) if "if" not in step or evaluate(step["if"], context)])
            )
    return taken


# ---------------------------------------------------------------------------
# Running the publish step against fixture archives
# ---------------------------------------------------------------------------


def write_release_assets(root: Path, *, signed: bool) -> Path:
    """Write each native build's archive, SHA-256 manifest and signing-status marker."""

    assets = root / "release-assets"
    assets.mkdir(parents=True)
    for platform, (_, arch) in NATIVE_TARGETS.items():
        target = f"{platform}-{arch}"
        archive = assets / f"krellbot-{target}.zip"
        archive.write_bytes(f"fixture archive {target}".encode())
        digest, size = hashlib.sha256(archive.read_bytes()).hexdigest(), archive.stat().st_size
        facts = {"arch": arch, "sha256": digest, "size": size}
        manifest = {"filename": archive.name, "os": platform, "source_commit": COMMIT, **facts}
        is_signed = signed and platform in VERIFIED_SIGNATURE
        marker = {"platform": platform, "sha": COMMIT, "install_smoke": "passed", "browser_smoke": "passed", **facts}
        marker.update(signing_requested=signed, signed=is_signed)
        marker["detail"] = VERIFIED_SIGNATURE[platform] if is_signed else "unsigned_preview"
        (assets / f"manifest-{target}.json").write_text(json.dumps(manifest), encoding="utf-8")
        (assets / f"signing-status-{target}.json").write_text(json.dumps(marker), encoding="utf-8")
    return assets


_GH_STUB = r"""
GITHUB_REF_NAME=v1.0.0
GITHUB_REPOSITORY=offline/example
GITHUB_SHA=__COMMIT__
python3() { local script=$1; shift; "__PYTHON__" "__REPO__/$script" "$@"; }
gh() {
    local IFS=$'\t'
    printf '%s\n' "$*" >>gh-calls
    case "$1 $2" in
        "release view") [ -e release-created ] && echo https://api.github.com/repos/offline/example/releases/123 ;;
        "release create") : >release-created ;;
        "api --paginate"|"release upload") ;;
        *) return 52 ;;
    esac
}
"""


def bash() -> str:
    return str(Path(os.environ["ProgramFiles"]) / "Git" / "bin" / "bash.exe") if os.name == "nt" else "bash"


def run_publish_step(root: Path, *, channel: str | None, signed: bool = False, text: str | None = None, tamper=None):
    """Run the publish step with ``gh`` stubbed; return the result and each gh call's arguments.

    No token reaches the script, so even a real ``gh`` could not publish.
    """

    root.mkdir(parents=True, exist_ok=True)
    assets = write_release_assets(root, signed=signed)
    if tamper is not None:
        tamper(assets)
    script = step_named(text or workflow_text(), "publish", "Upload zips to the tag release")["run"]
    stub = _GH_STUB.replace("__COMMIT__", COMMIT).replace("__PYTHON__", Path(sys.executable).as_posix())
    (root / "publish.sh").write_text(stub.replace("__REPO__", REPO_ROOT.as_posix()) + script, "utf-8", newline="\n")
    env = dict(os.environ, PYTHONUTF8="1")
    for withheld in ("RELEASE_CHANNEL", "GH_TOKEN", "GITHUB_TOKEN"):
        env.pop(withheld, None)
    if channel is not None:
        env["RELEASE_CHANNEL"] = channel
    result = subprocess.run(
        [bash(), "publish.sh"], cwd=root, env=env, capture_output=True, encoding="utf-8", check=False, timeout=60
    )
    calls = (root / "gh-calls").read_text(encoding="utf-8").splitlines() if (root / "gh-calls").exists() else []
    return result, [line.split("\t") for line in calls]


# ---------------------------------------------------------------------------
# The checksum manifest and signing status go up beside each ZIP
# ---------------------------------------------------------------------------


def _evidence_problems(root: Path, *, channel: str, signed: bool, text: str | None = None) -> list[str]:
    result, calls = run_publish_step(root, channel=channel, signed=signed, text=text)
    uploads = [call for call in calls if call[:3] == ["release", "upload", "v1.0.0"]]
    if result.returncode != 0 or len(uploads) != 1:
        return [f"no single upload (exit {result.returncode}): {result.stderr.strip()}"]
    uploaded = {Path(argument).name for argument in uploads[0][3:] if argument.startswith("release-assets/")}
    zips = sorted(name for name in uploaded if name.endswith(".zip"))
    problems = [] if zips == ["krellbot-macos-arm64.zip", "krellbot-windows-x86_64.zip"] else [f"ZIPs: {zips}"]
    problems += [f"Linux evidence published: {name}" for name in sorted(uploaded) if "linux" in name]
    for archive in zips:
        target = archive.removeprefix("krellbot-").removesuffix(".zip")
        for companion in (f"manifest-{target}.json", f"signing-status-{target}.json"):
            if companion not in uploaded:
                problems.append(f"{archive} is published without {companion}")
    return problems


@pytest.mark.parametrize(("channel", "signed"), [("prerelease", False), ("prerelease", True), ("ga", True)])
def test_each_published_zip_carries_its_sha256_manifest_and_signing_status(tmp_path, channel, signed) -> None:
    assert _evidence_problems(tmp_path, channel=channel, signed=signed) == []


def test_a_release_upload_missing_the_manifest_or_signing_status_is_caught(tmp_path) -> None:
    bare = mutate(workflow_text(), '"${zips[@]}" "${evidence[@]}" --repo', '"${zips[@]}" --repo')
    problems = _evidence_problems(tmp_path / "bare", channel="prerelease", signed=False, text=bare)
    assert "krellbot-windows-x86_64.zip is published without manifest-windows-x86_64.json" in problems
    assert "krellbot-macos-arm64.zip is published without signing-status-macos-arm64.json" in problems
    no_status = mutate(workflow_text(), ' "release-assets/signing-status-${target}.json")', ")")
    assert _evidence_problems(tmp_path / "no-status", channel="prerelease", signed=False, text=no_status) == [
        "krellbot-macos-arm64.zip is published without signing-status-macos-arm64.json",
        "krellbot-windows-x86_64.zip is published without signing-status-windows-x86_64.json",
    ]


def test_publish_refuses_a_manifest_that_does_not_record_its_zips_digest(tmp_path) -> None:
    def record_another_digest(assets: Path) -> None:
        manifest = assets / "manifest-windows-x86_64.json"
        manifest.write_text(json.dumps({**json.loads(manifest.read_text("utf-8")), "sha256": "0" * 64}), "utf-8")

    result, calls = run_publish_step(tmp_path, channel="prerelease", tamper=record_another_digest)
    assert result.returncode != 0 and "Archive manifest mismatch for sha256" in result.stderr
    assert [call for call in calls if call[0] == "release" and call[1] != "view"] == []


# ---------------------------------------------------------------------------
# A normal release needs the ga channel and every platform signed
# ---------------------------------------------------------------------------

# (RELEASE_CHANNEL, every platform signed): the release created, None for nothing at all.
GA_GATE = {
    ("ga", True): "release",
    ("ga", False): None,
    ("prerelease", True): "prerelease",
    ("prerelease", False): "prerelease",
    (None, True): "prerelease",
}


def _published(root: Path, channel: str | None, signed: bool, text: str | None = None) -> str | None:
    result, calls = run_publish_step(root, channel=channel, signed=signed, text=text)
    created = [call for call in calls if call[:2] == ["release", "create"]]
    uploaded = [call for call in calls if call[:2] == ["release", "upload"]]
    if not created and not uploaded:
        return None
    assert result.returncode == 0 and len(created) == len(uploaded) == 1, (result.stderr, calls)
    return "prerelease" if "--prerelease" in created[0] else "release"


def test_only_the_ga_channel_with_every_platform_signed_publishes_a_normal_release(tmp_path) -> None:
    assert {case: _published(tmp_path / f"{case[0]}-{case[1]}", *case) for case in GA_GATE} == GA_GATE


def test_a_ga_gate_without_the_signing_check_or_the_prerelease_flag_is_caught(tmp_path) -> None:
    unchecked = mutate(workflow_text(), ' --verify-archives --channel "$channel")"', ' --verify-archives)"')
    assert _published(tmp_path / "unchecked", "ga", False, unchecked) == "release"
    promoted = mutate(workflow_text(), "prerelease) prerelease_flag=--prerelease ;;", "prerelease) prerelease_flag= ;;")
    assert _published(tmp_path / "promoted", "prerelease", False, promoted) == "release"


def test_ga_notes_need_verified_archives_with_every_signable_platform_signed(tmp_path) -> None:
    unsigned = write_release_assets(tmp_path / "unsigned", signed=False)
    signed = write_release_assets(tmp_path / "signed", signed=True)
    with pytest.raises(ValueError, match="every platform signed; not signed: macos, windows"):
        build_notes(root=unsigned, sha=COMMIT, verify_archives=True, channel="ga")
    with pytest.raises(ValueError, match="needs verified archives"):
        build_notes(root=signed, sha=COMMIT, channel="ga")
    notes = build_notes(root=signed, sha=COMMIT, verify_archives=True, channel="ga")
    assert "notarized, stapled Krellbot.app" in notes and "prerelease" not in notes.lower()
    assert "Still a prerelease" in build_notes(root=signed, sha=COMMIT, verify_archives=True)
    for channel in ("restricted", "GA", ""):
        with pytest.raises(ValueError, match="publishes nothing"):
            build_notes(root=signed, sha=COMMIT, verify_archives=True, channel=channel)


# ---------------------------------------------------------------------------
# The build's inputs: pinned actions, locked dependencies, Python 3.13
# ---------------------------------------------------------------------------

# Still on a tag: tests/test_f03_release_shell.py pins this reference and the
# owner has not named that test for edit. Drop the entry once it is pinned.
AWAITING_OWNER_TEST_EDIT = {"actions/setup-node@v4"}


def action_references(text: str) -> list[str]:
    return [step["uses"] for job in jobs(text).values() for step in steps(job) if "uses" in step]


def unpinned_actions(text: str) -> list[str]:
    """``uses:`` lines that are not a full commit SHA labelled with its version, as ci.yml pins."""

    return [
        line.split("uses:", 1)[1].strip()
        for line in text.splitlines()
        if re.match(r"\s*(?:- )?uses:", line) and not re.search(r"@[0-9a-f]{40} # v\d+\.\d+\.\d+\b", line)
    ]


def test_every_release_action_is_pinned_to_a_labelled_full_commit_sha() -> None:
    text = workflow_text()
    assert len(action_references(text)) >= 9, "the reader must see the workflow's actions"
    assert set(unpinned_actions(text)) == AWAITING_OWNER_TEST_EDIT


def test_a_tag_short_or_unlabelled_action_pin_is_caught() -> None:
    pin = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1 (Node 24)"
    assert pin in workflow_text()
    for loose in ("actions/checkout@v7", "actions/checkout@3d3c42e", pin.split(" #")[0]):
        assert loose in unpinned_actions(workflow_text().replace(pin, loose, 1))


def lock_bypasses(text: str) -> list[str]:
    """Ways the release build could install something ``uv.lock`` does not pin."""

    scripts = "\n".join(step.get("run", "") for job in jobs(text).values() for step in steps(job))
    commands = re.findall(r"\buv (?:sync|lock|add|pip install)\b[^\n]*", scripts)
    problems = [command for command in commands if not command.startswith("uv sync --frozen")]
    if not any(command.startswith("uv sync --frozen") for command in commands):
        problems.append("nothing runs uv sync --frozen")
    if keys(keys(jobs(text)["build"], 4).get("env", ""), 0).get("UV_FROZEN") != "1":
        problems.append("uv run may re-lock without UV_FROZEN=1")
    return problems


def test_release_build_installs_exactly_what_uv_lock_pins() -> None:
    assert lock_bypasses(workflow_text()) == []


def test_a_release_build_that_can_re_lock_is_caught() -> None:
    assert lock_bypasses(mutate(workflow_text(), "uv sync --frozen --group dev", "uv sync --group dev")) == [
        "uv sync --group dev",
        "nothing runs uv sync --frozen",
    ]
    assert lock_bypasses(mutate(workflow_text(), '      UV_FROZEN: "1"\n', "")) == [
        "uv run may re-lock without UV_FROZEN=1"
    ]


def freeze_pythons(text: str) -> list[str]:
    """Python versions the release build sets up or asks uv for."""

    setups = [
        keys(step.get("with", ""), 0).get("python-version")
        for job in jobs(text).values()
        for step in steps(job)
        if step.get("uses", "").startswith(("astral-sh/setup-uv@", "actions/setup-python@"))
    ]
    overrides = re.findall(r"\buv\b[^\n]*--python[ =](\S+)|^\s*UV_PYTHON: *(\S+)", text, re.MULTILINE)
    return setups + [flag or variable for flag, variable in overrides]


def test_release_build_freezes_with_python_3_13_which_ci_tests() -> None:
    assert freeze_pythons(workflow_text()) == ["3.13"]
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert re.search(r'^\s+python: \[[^\]]*"3\.13"', ci, re.MULTILINE)


def test_a_release_build_on_another_python_is_caught() -> None:
    assert freeze_pythons(mutate(workflow_text(), 'python-version: "3.13"', 'python-version: "3.11"')) == ["3.11"]
    overridden = mutate(workflow_text(), "uv sync --frozen --group dev", "uv sync --frozen --group dev --python 3.12")
    assert freeze_pythons(overridden) == ["3.13", "3.12"]
