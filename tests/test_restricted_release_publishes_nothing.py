"""The restricted release channel builds and signs but publishes nothing.

A restricted run creates no GitHub release, pushes no tag, uploads no
installer manifest and pushes no image. It does not deliver archives as
workflow artifacts either: a public repository's artifacts are readable by
anyone with read access. The owner hands its archives to named testers.

These tests read ``release-frozen.yml`` and work out from its ``if:``
conditions which jobs and steps a run takes. Nothing runs against GitHub.

What a step publishes is read from its ``uses:`` action and from its ``run:``
script, in the shell GitHub would run it in: ``gh release`` and ``gh api``
and ``curl`` calls by request method, outside shell comments, and ``git
push``, ``git tag`` and ``docker``, ``podman`` and ``oras`` pushes anywhere
in the script, comments included.

These raise Unmodelled and fail the test, never counting as publishing
nothing: an ``if:`` the reader cannot evaluate, a step that writes the runner
env file (``GITHUB_ENV``), an action it has not classified, a shell other
than bash, sh, pwsh and powershell, a ``gh`` or ``curl`` call it cannot
classify, and any of these written as a literal command word outside a shell
comment: wget, Invoke-RestMethod, Invoke-WebRequest, irm, iwr, httpie
(``http``, ``https``), twine upload, npm publish, uv publish, aws s3, aws
s3api, gsutil, scp and rsync. The same words in quoted or echo text raise
too, with a note on what to do.

Not read: a client reached through a shell expansion such as
``"${WGET:-wget}"`` or named in env, network calls from inline python or
node code, .NET web clients such as ``Net.WebClient``, and Start-BitsTransfer.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import textwrap

import pytest

from tests.test_release_publishes_checksums import (
    Unmodelled,
    bash,
    jobs,
    keys,
    mutate,
    render,
    run_publish_step,
    simulate,
    step_named,
    steps,
    workflow_text,
)

RELEASE_VARIABLES = {"KRELLBOT_SIGN_RELEASE": "true", "KRELLBOT_RELEASE_BASE_URL": "https://example.invalid/"}
DISPATCH = {"event": "workflow_dispatch", "ref": "refs/heads/release/1.0"}
TAG_PUSH = {"event": "push", "ref": "refs/tags/v1.0.0-rc.1"}
RESTRICTED_RUNS = {
    "dispatch with the restricted input": {
        **DISPATCH,
        "inputs": {"release_channel": "restricted", "sign_release": True},
    },
    "restricted variable over a prerelease dispatch": {
        **DISPATCH,
        "inputs": {"release_channel": "prerelease", "sign_release": True},
        "variables": {"KRELLBOT_RELEASE_CHANNEL": "restricted"},
    },
    "tag push with the restricted variable": {
        **TAG_PUSH,
        "variables": {"KRELLBOT_RELEASE_CHANNEL": "restricted", **RELEASE_VARIABLES},
    },
    "tag push with the variable spelled Restricted": {
        **TAG_PUSH,
        "variables": {"KRELLBOT_RELEASE_CHANNEL": "Restricted", **RELEASE_VARIABLES},
    },
}
PRERELEASE_TAG_PUSH = {**TAG_PUSH, "variables": RELEASE_VARIABLES}

# actions/github-script runs any code it is given with the job's token, so it counts as publishing.
_PUBLISHING_ACTION = re.compile(
    r"(?:softprops/action-gh-release|ncipollo/release-action|actions/(?:create-release|upload-release-asset"
    r"|upload-pages-artifact|deploy-pages|github-script)|docker/(?:build-push|login)-action"
    r"|redhat-actions/push-to-registry)@"
)
# Actions known not to publish (upload-artifact is judged by what it uploads). Any other action
# fails the test until it is classified here or above.
_NON_PUBLISHING_ACTION = re.compile(
    r"(?:actions/(?:checkout|setup-node|upload-artifact|download-artifact)|astral-sh/setup-uv)@"
)
_TAG_OR_IMAGE_PUSH = re.compile(r"\bgit (?:push|tag)\b|\b(?:docker|podman|oras) push\b|\bbuildx\b[^\n]*--push\b")
# Every gh or curl word outside a shell comment counts, in strings too: a false alarm fails loudly,
# a miss passes.
_CLIENT = re.compile(r"(?<![\w$.{-])(?:[\w.-]*/)*(?P<client>gh|curl)(?:\.exe)?(?![\w.-])")


def _then(client: str, verb: str) -> str:
    """``client`` followed, later in the same command, by the word ``verb``."""

    return rf"{client}(?=(?:[ \t]+[^\s;&|]+)*?[ \t]+{verb}(?![^\s;&|)]))"


# Clients that can publish but that this reader does not read: one written as a literal word
# outside a shell comment, in strings too, fails the test. PowerShell matches command names
# ignoring case.
_UNREAD_CLIENTS = (
    "wget",
    "http",
    "https",
    "gsutil",
    "scp",
    "rsync",
    "(?i:invoke-restmethod)",
    "(?i:invoke-webrequest)",
    "(?i:irm)",
    "(?i:iwr)",
    _then("twine", "upload"),
    _then("npm", "publish"),
    _then("uv", "publish"),
    _then("aws", "s3(?:api)?"),
)
# A command word starts a line or follows whitespace, ;&|()`{ a quote or a backslash, so an option
# value such as --proto =https is not one.
_UNREAD_CLIENT = re.compile(
    rf"(?<![^\s;&|()'\"`{{\\])(?:[\w.-]*/)*(?P<client>{'|'.join(_UNREAD_CLIENTS)})(?:\.exe)?(?![^\s;&|)])"
)
# Paths through which an artifact upload would deliver archives or installer manifests.
_DELIVERED = re.compile(r"\.zip\b|manifest|signing-status|artifacts/")
# What a maintainer should do when a client word in a script cannot be read.
_REMEDY = "if this is only text, reword it; if it is a command, add it to the reader"
# How each modelled shell continues a line.
_CONTINUATION = {"bash": "\\\n", "sh": "\\\n", "pwsh": "`\n", "powershell": "`\n"}
# The shell GitHub gives a run step without shell: when no defaults.run.shell applies, by runner.
_RUNNER_SHELL = {"windows-": "pwsh", "ubuntu-": "bash", "macos-": "bash"}


def publishing(step: dict[str, str], *, default_shell: str = "bash") -> list[str]:
    """Why ``step`` would publish something, if it would. Raises Unmodelled if it cannot tell."""

    uses = step.get("uses", "")
    if uses and not (_PUBLISHING_ACTION.match(uses) or _NON_PUBLISHING_ACTION.match(uses)):
        raise Unmodelled(
            f"cannot tell whether uses: {uses} publishes; classify it in _NON_PUBLISHING_ACTION or"
            " _PUBLISHING_ACTION in tests/test_restricted_release_publishes_nothing.py"
        )
    reasons = [f"uses {uses}"] if _PUBLISHING_ACTION.match(uses) else []
    if uses.startswith("actions/upload-artifact@") and _DELIVERED.search(keys(step.get("with", ""), 0).get("path", "")):
        reasons.append("uploads archives or manifests as a workflow artifact")
    script = step.get("run", "")
    reasons += [f"runs {match[0]!r}" for match in _TAG_OR_IMAGE_PUSH.finditer(script)]
    return reasons + (release_commands(script, shell=step.get("shell", default_shell)) if script else [])


def default_shell(text: str, job: str, leg: dict) -> str:
    """The shell GitHub gives a run step with no shell key: defaults.run.shell of the job, of the workflow, else by runner."""

    settings = keys(jobs(text)[job], 4)
    for defaults in (settings.get("defaults"), keys(text, 0).get("defaults")):
        if defaults is None:
            continue
        shell = keys(keys(defaults, 0).get("run", ""), 0).get("shell")
        if shell:
            return shell
        if "shell" in defaults:
            raise Unmodelled(f"cannot read defaults: {defaults.strip()}")
    runner = render(settings.get("runs-on", ""), {"matrix": leg})
    for prefix, shell in _RUNNER_SHELL.items():
        if runner.startswith(prefix):
            return shell
    raise Unmodelled(f"cannot tell which shell runs-on: {runner} gives a step without shell:")


def release_commands(script: str, *, shell: str = "bash") -> list[str]:
    """Why ``script`` would publish through ``gh`` or ``curl``. Raises Unmodelled for a call it cannot classify."""

    if shell not in _CONTINUATION:
        raise Unmodelled(f"cannot read a script for shell: {shell}; only bash, sh, pwsh and powershell are modelled")
    script = _scan(script, shell, strip=True)[0].replace(_CONTINUATION[shell], " ")
    script, quoted = _scan(script, shell)
    if unread := _UNREAD_CLIENT.search(script):
        raise Unmodelled(f"cannot tell whether {unread['client']!r} publishes: this reader does not read it; {_REMEDY}")
    reasons = []
    for match in _CLIENT.finditer(script):
        if shell == "powershell" and match["client"] == "curl" and not match[0].endswith(".exe"):
            raise Unmodelled(
                f"cannot tell what {match[0]!r} runs: Windows PowerShell runs Invoke-WebRequest; write curl.exe"
            )
        try:
            command, words, expands = _command(script, match, shell)
            method = (_gh if match["client"] == "gh" else _curl)(command, words, expands)
        except Unmodelled as error:
            if quoted[match.start()]:
                raise Unmodelled(f"{error}; {match['client']!r} is inside quotes: {_REMEDY}") from None
            raise
        if method == "release":
            reasons.append("runs 'gh release'")
        elif method not in ("GET", "HEAD"):
            reasons.append(f"runs {'gh api' if match['client'] == 'gh' else 'curl'!r} as {method}")
    return reasons


def _scan(script: str, shell: str, *, strip: bool = False) -> tuple[str, list[bool]]:
    """For each character of ``script``, whether it lies inside quotes; with ``strip``, comments blanked too.

    A comment starts at a ``#`` that begins a word outside quotes and runs to the end of the line,
    even when the line ends in a continuation: bash and PowerShell agree on that.
    """

    escape = "`" if shell in ("pwsh", "powershell") else "\\"
    text, quoted, quote, index = list(script), [False] * len(script), None, 0
    while index < len(script):
        char = script[index]
        quoted[index] = quote is not None
        if char == escape and quote != "'":
            quoted[index + 1 : index + 2] = [quote is not None] * len(script[index + 1 : index + 2])
            index += 2
            continue
        if quote:
            quote = None if char == quote else quote
        elif char in "'\"":
            quote = char
        elif strip and char == "#" and (index == 0 or script[index - 1].isspace() or script[index - 1] in ";&|("):
            end = script.find("\n", index)
            end = len(script) if end < 0 else end
            text[index:end] = " " * (end - index)
            index = end
            continue
        index += 1
    return "".join(text), quoted


# A redirection from its operator on: the operator, a duplicated descriptor or the word it names.
_REDIRECTION = re.compile(r"(?:<<<|<<-?|<>|>>|>\||<|>)&?[ \t]*(?:'[^']*'|\"(?:\\.|[^\"\\])*\"|[^\s;&|)<>'\"])*")


def _command(script: str, match: re.Match, shell: str = "bash") -> tuple[str, list[str], bool]:
    """The text and arguments of the command ``match`` starts, and whether the shell could add arguments.

    The command ends where the shell would end it, and its redirections are not arguments. An
    unquoted expansion (or PowerShell splatting) can add arguments, and a word that starts with a
    variable can turn out to be an option.
    """

    pwsh = shell in ("pwsh", "powershell")
    escape = "`" if pwsh else "\\"
    quote, end, expands, kept = None, match.end(), False, ""
    while end < len(script):
        char = script[end]
        if char == escape and quote != "'":
            kept, end = kept + script[end : end + 2], end + 2
            continue
        if quote:
            quote = None if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "$" or (pwsh and char == "@" and not kept[-1:].strip()):
            expands = True
        elif char in "<>":
            kept = re.sub(r"(?<!\S)(?:[0-9]+|\*)$", "", kept) + " "  # with the descriptor written before it
            end = _REDIRECTION.match(script, end).end()
            continue
        elif char in ";&|)\n" or (char == "`" and not pwsh) or (char == "#" and script[end - 1].isspace()):
            break
        kept, end = kept + char, end + 1
    command = script[match.start() : end].strip()
    lexer = shlex.shlex(kept, posix=True)
    lexer.whitespace_split, lexer.commenters, lexer.escape = True, "", escape
    try:
        words = list(lexer)
    except ValueError as error:
        raise Unmodelled(f"cannot read {command!r}: {error}") from None
    return command, words, expands or any(word.startswith("$") for word in words)


def _method(command: str, method: str) -> str:
    if not re.fullmatch(r"[A-Z]+", method.upper()):
        raise Unmodelled(f"cannot tell which method {command!r} sends")
    return method.upper()


# The gh api options that take a value, and what the value decides.
_GH_API_OPTIONS = {
    **dict.fromkeys(("-X", "--method"), "method"),
    **dict.fromkeys(("-f", "-F", "--field", "--raw-field", "--input"), "field"),
    **dict.fromkeys(("-H", "--header", "-q", "--jq", "-t", "--template", "--hostname", "-p", "--preview", "--cache")),
}
_GH_API_SWITCHES = {"--paginate", "--slurp", "-i", "--include", "--silent", "--verbose"}


def _gh(command: str, words: list[str], expands: bool) -> str:
    """The method of gh api: -X or --method, else POST once a field is given, else GET. gh release is "release"."""

    if words[:1] == ["release"]:
        return "release"
    if words[:1] != ["api"]:
        raise Unmodelled(f"cannot tell whether {command!r} publishes")
    if expands:
        raise Unmodelled(f"cannot tell whether {command!r} publishes: the shell may add arguments")
    method, fields, endpoints, rest = None, False, [], iter(words[1:])
    for word in rest:
        if word in _GH_API_SWITCHES:
            continue
        if not word.startswith("-"):
            endpoints.append(word)
            continue
        option, equals, value = word.partition("=") if word.startswith("--") else (word[:2], "", word[2:])
        if option not in _GH_API_OPTIONS:
            raise Unmodelled(f"cannot tell whether {command!r} publishes: {word} is not modelled")
        if not (value or equals):
            value = next(rest, "")
        if _GH_API_OPTIONS[option] == "method":
            method = value
        fields = fields or _GH_API_OPTIONS[option] == "field"
    if len(endpoints) != 1:
        raise Unmodelled(f"cannot tell what {command!r} calls")
    return _method(command, ("POST" if fields else "GET") if method is None else method)


# The curl options that send a body, and the method the body gives the request.
_CURL_BODY = dict.fromkeys(
    ("--data", "--data-ascii", "--data-binary", "--data-raw", "--data-urlencode", "--json", "--form", "--form-string"),
    "POST",
)
_CURL_BODY["--upload-file"] = "PUT"
# Long options known to leave the method alone and send no body (--head sends a HEAD request).
# curl also takes any unambiguous prefix of a long option, so a long option not named here or
# above, abbreviated or unknown, fails the test. --insecure stays out on purpose.
_CURL_OTHER = {"--retry", "--retry-delay", "--retry-max-time", "--retry-all-errors", "--retry-connrefused"}
_CURL_OTHER |= {"--no-progress-meter", "--silent", "--show-error", "--fail", "--fail-with-body"}
_CURL_OTHER |= {"--proto", "--proto-redir", "--tlsv1.2", "--tlsv1.3", "--tls-max", "--http1.1", "--http2"}
_CURL_OTHER |= {"--connect-timeout", "--max-time", "--max-redirs", "--location"}
_CURL_OTHER |= {"--output", "--remote-name", "--create-dirs", "--head", "--compressed", "--user-agent", "--header"}
_CURL_OTHER |= {"--write-out", "--include", "--verbose", "--user", "--url"}


def _curl(command: str, words: list[str], expands: bool) -> str:
    """curl's method: -X or --request, else PUT to upload a file, POST to send a body, else GET.

    Which short options take a value is not modelled, so every word that looks like one is read
    as options: a false alarm fails loudly, a miss would pass.
    """

    if expands:
        raise Unmodelled(f"cannot tell whether {command!r} publishes: the shell may add arguments")
    method, body, rest = None, None, iter(words)
    for word in rest:
        if word.startswith("--"):
            option, equals, value = word.partition("=")
            option = "--" + option[len("--expand-") :] if option.startswith("--expand-") else option
            if option == "--config":
                raise Unmodelled(f"cannot tell whether {command!r} publishes: it reads options from a file")
            if option == "--request":
                method = value if equals else next(rest, "")
            elif option in _CURL_BODY:
                body = body or _CURL_BODY[option]
            elif option not in _CURL_OTHER:
                raise Unmodelled(
                    f"cannot tell whether {command!r} publishes: {option} is not a curl option it knows; once you"
                    " have checked that it neither changes the method nor sends a body, add it to _CURL_OTHER"
                )
            continue
        for index, letter in enumerate(word[1:] if word.startswith("-") else "", start=2):
            if letter == "K":
                raise Unmodelled(f"cannot tell whether {command!r} publishes: it reads options from a file")
            if letter in "dFT":
                body = body or ("PUT" if letter == "T" else "POST")
            if letter == "X":
                method = word[index:] or next(rest, "")
                break
    method = _method(command, (body or "GET") if method is None else method)
    return f"{method} with a body" if body and method in ("GET", "HEAD") else method


def published_by(text: str, run: dict) -> list[str]:
    """Everything a run of the workflow in ``text`` would publish."""

    taken = simulate(text, **run)
    found = ["the publish job runs"] if "publish" in taken else []
    for job, legs in taken.items():
        for leg, run_steps in legs:
            where = f"{job} {leg.get('platform_tag', '')}".strip()
            for step in run_steps:
                shell = default_shell(text, job, leg) if "run" in step and "shell" not in step else "bash"
                found += [
                    f"{where}: {step.get('name') or step['uses']}: {why}"
                    for why in publishing(step, default_shell=shell)
                ]
    return found


@pytest.mark.parametrize("run", RESTRICTED_RUNS.values(), ids=RESTRICTED_RUNS.keys())
def test_restricted_run_publishes_nothing(run) -> None:
    assert published_by(workflow_text(), run) == []


@pytest.mark.parametrize("run", RESTRICTED_RUNS.values(), ids=RESTRICTED_RUNS.keys())
def test_restricted_run_still_builds_verifies_and_signs_every_platform(run) -> None:
    built = {
        leg["platform_tag"]: {step.get("name") for step in run_steps}
        for leg, run_steps in simulate(workflow_text(), **run)["build"]
    }
    assert set(built) == {"linux", "macos", "windows"}
    for names in built.values():
        assert {
            "Build frozen one-dir binary",
            "Build immutable archive and manifest",
            "Write signing status marker",
        } <= names
    assert "Sign macOS Developer ID Application, notarize, and staple" in built["macos"]
    assert "Sign Windows Authenticode" in built["windows"]
    assert "Record Linux checksum-pinned signing policy" in built["linux"]


def test_a_prerelease_tag_push_still_publishes() -> None:
    """Control: the same reading of the workflow finds a normal run's publishing."""

    published = published_by(workflow_text(), PRERELEASE_TAG_PUSH)
    assert "the publish job runs" in published
    assert sum("Upload archive and manifest: uploads archives" in item for item in published) == 3
    assert any(item.startswith("publish: Upload zips to the tag release: runs 'gh release'") for item in published)


def test_an_unknown_channel_publishes_nothing_and_fails_the_build_first() -> None:
    typo = {**PRERELEASE_TAG_PUSH, "variables": {**RELEASE_VARIABLES, "KRELLBOT_RELEASE_CHANNEL": "restrcited"}}
    assert published_by(workflow_text(), typo) == []

    resolve = step_named(workflow_text(), "build", "Resolve the release channel")
    assert steps(jobs(workflow_text())["build"])[0] == resolve, "the channel is checked before anything is built"
    accepted = {
        channel: subprocess.run(
            [bash(), "-c", resolve["run"]],
            env={**os.environ, "RELEASE_CHANNEL": channel},
            capture_output=True,
            check=False,
            timeout=30,
        ).returncode
        == 0
        for channel in ("prerelease", "ga", "restricted", "restrcited", "GA", "")
    }
    assert accepted == {"prerelease": True, "ga": True, "restricted": True, "restrcited": False, "GA": False, "": False}


@pytest.mark.parametrize("channel", ["restricted", "restrcited"])
def test_the_publish_step_itself_refuses_a_channel_that_publishes_nothing(tmp_path, channel) -> None:
    result, calls = run_publish_step(tmp_path, channel=channel, signed=True)
    assert result.returncode != 0 and f"Release channel '{channel}' publishes nothing" in result.stdout
    assert calls == []


def _pushes(text: str) -> list[str]:
    """Steps that push a tag or an image or use a publishing action, in any run."""

    return [
        f"{job}: {step.get('name') or step['uses']}"
        for job, body in jobs(text).items()
        for step in steps(body)
        if _TAG_OR_IMAGE_PUSH.search(step.get("run", "")) or _PUBLISHING_ACTION.match(step.get("uses", ""))
    ]


def _insert_step(text: str, step: str) -> str:
    anchor = "      - name: Upload archive and manifest\n"
    return mutate(text, anchor, f"      - name: {step}\n\n{anchor}")


def test_no_release_workflow_step_pushes_a_tag_or_an_image() -> None:
    assert _pushes(workflow_text()) == []
    image = _insert_step(workflow_text(), "Push the image\n        run: docker push ghcr.io/example/krellbot:rc")
    assert _pushes(image) == ["build: Push the image"]


# ---------------------------------------------------------------------------
# A restricted run signs: one that does not request signing fails closed
# ---------------------------------------------------------------------------

_SIGNING_STEP = "Resolve whether platform signing is requested"


def resolve_signing(tmp_path, *, channel: str, event: str, inputs=None, variables=None):
    """Run the signing step's script under bash, its env rendered for one run; return the result and its outputs.

    ``RELEASE_CHANNEL`` comes from the workflow's own expression and must resolve to ``channel``.
    """

    text = workflow_text()
    step = step_named(text, "build", _SIGNING_STEP)
    contexts = {"github": {"event_name": event}, "inputs": inputs or {}, "vars": variables or {}}
    env = {key: render(value, contexts) for key, value in keys(step["env"], 0).items()}
    env["RELEASE_CHANNEL"] = render(keys(keys(text, 0)["env"], 0)["RELEASE_CHANNEL"], contexts)
    assert env["RELEASE_CHANNEL"] == channel
    result = subprocess.run(
        [bash(), "-c", step["run"]],
        cwd=tmp_path,
        env={**os.environ, **env, "GITHUB_OUTPUT": "github-output"},
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    output = tmp_path / "github-output"
    return result, output.read_text(encoding="utf-8").splitlines() if output.exists() else []


_UNSIGNED_RESTRICTED_RUNS = {
    "dispatch with the restricted input": {
        "event": "workflow_dispatch",
        "inputs": {"release_channel": "restricted", "sign_release": False},
    },
    "restricted variable over a prerelease dispatch": {
        "event": "workflow_dispatch",
        "inputs": {"release_channel": "prerelease", "sign_release": False},
        "variables": {"KRELLBOT_RELEASE_CHANNEL": "restricted"},
    },
    "tag push with the restricted variable": {"event": "push", "variables": {"KRELLBOT_RELEASE_CHANNEL": "restricted"}},
    "tag push with KRELLBOT_SIGN_RELEASE=false": {
        "event": "push",
        "variables": {"KRELLBOT_RELEASE_CHANNEL": "restricted", "KRELLBOT_SIGN_RELEASE": "false"},
    },
}
_SIGNED_RESTRICTED_RUNS = {
    "dispatch with sign_release": {
        "event": "workflow_dispatch",
        "inputs": {"release_channel": "restricted", "sign_release": True},
    },
    "tag push with KRELLBOT_SIGN_RELEASE=true": {
        "event": "push",
        "variables": {"KRELLBOT_RELEASE_CHANNEL": "restricted", "KRELLBOT_SIGN_RELEASE": "true"},
    },
    "tag push with KRELLBOT_SIGN_RELEASE=1": {
        "event": "push",
        "variables": {"KRELLBOT_RELEASE_CHANNEL": "restricted", "KRELLBOT_SIGN_RELEASE": "1"},
    },
}
_UNSIGNED_PUBLISHING_RUNS = {
    "prerelease tag push": {"channel": "prerelease", "event": "push"},
    "prerelease dispatch": {
        "channel": "prerelease",
        "event": "workflow_dispatch",
        "inputs": {"release_channel": "prerelease", "sign_release": False},
    },
    "ga tag push": {"channel": "ga", "event": "push", "variables": {"KRELLBOT_RELEASE_CHANNEL": "ga"}},
}


@pytest.mark.parametrize("run", _UNSIGNED_RESTRICTED_RUNS.values(), ids=_UNSIGNED_RESTRICTED_RUNS.keys())
def test_a_restricted_run_that_does_not_request_signing_fails_and_names_the_remedy(tmp_path, run) -> None:
    result, _ = resolve_signing(tmp_path, channel="restricted", **run)
    errors = [line for line in result.stdout.splitlines() if line.startswith("::error::")]
    assert result.returncode != 0 and len(errors) == 1, result.stdout + result.stderr
    assert "sign_release=true" in errors[0] and "KRELLBOT_SIGN_RELEASE=true" in errors[0], errors


@pytest.mark.parametrize("run", _SIGNED_RESTRICTED_RUNS.values(), ids=_SIGNED_RESTRICTED_RUNS.keys())
def test_a_restricted_run_that_requests_signing_goes_on_to_sign(tmp_path, run) -> None:
    result, outputs = resolve_signing(tmp_path, channel="restricted", **run)
    assert result.returncode == 0, result.stdout + result.stderr
    assert outputs == ["requested=true"]


@pytest.mark.parametrize("run", _UNSIGNED_PUBLISHING_RUNS.values(), ids=_UNSIGNED_PUBLISHING_RUNS.keys())
def test_prerelease_and_ga_runs_that_do_not_request_signing_still_build_unsigned(tmp_path, run) -> None:
    result, outputs = resolve_signing(tmp_path, **run)
    assert result.returncode == 0, result.stdout + result.stderr
    assert outputs == ["requested=false"]


@pytest.mark.parametrize(
    "run",
    [RESTRICTED_RUNS["dispatch with the restricted input"], RESTRICTED_RUNS["tag push with the restricted variable"]],
)
def test_the_signing_check_runs_on_every_leg_of_a_restricted_run(run) -> None:
    legs = simulate(workflow_text(), **run)["build"]
    assert {leg["platform_tag"]: _SIGNING_STEP in {step.get("name") for step in taken} for leg, taken in legs} == {
        "macos": True,
        "linux": True,
        "windows": True,
    }


def test_a_failed_signing_check_fails_the_run_since_nothing_in_the_build_job_continues_on_error() -> None:
    build = jobs(workflow_text())["build"]
    assert "continue-on-error" not in keys(build, 4), "the build job must not continue on error"
    assert [step.get("name") or step.get("uses") for step in steps(build) if "continue-on-error" in step] == []


@pytest.mark.parametrize(
    ("event", "ref"),
    [("pull_request", "refs/pull/1/merge"), ("merge_group", "refs/heads/gh-readonly-queue/main/pr-1-abc")],
)
def test_pull_requests_and_merge_groups_skip_the_signing_check(event, ref) -> None:
    # Even with the restricted variable set, which is the case a widened if: would let through.
    restricted = {"KRELLBOT_RELEASE_CHANNEL": "restricted"}
    legs = simulate(workflow_text(), event=event, ref=ref, variables=restricted)["build"]
    assert {leg["platform_tag"]: _SIGNING_STEP in {step.get("name") for step in taken} for leg, taken in legs} == {
        "macos": False,
        "linux": False,
        "windows": False,
    }


# ---------------------------------------------------------------------------
# Each guard is load-bearing: without it a restricted run would publish
# ---------------------------------------------------------------------------


def test_archive_artifacts_without_the_channel_guard_are_caught() -> None:
    text = mutate(
        workflow_text(), "\n          && (env.RELEASE_CHANNEL == 'prerelease' || env.RELEASE_CHANNEL == 'ga')", ""
    )
    published = published_by(text, RESTRICTED_RUNS["dispatch with the restricted input"])
    assert len(published) == 3 and all("Upload archive and manifest" in item for item in published), published


def test_a_publish_job_without_the_channel_guard_is_caught() -> None:
    guard = " && contains(fromJSON('[\"prerelease\", \"ga\"]'), vars.KRELLBOT_RELEASE_CHANNEL || 'prerelease')"
    published = published_by(
        mutate(workflow_text(), guard, ""), RESTRICTED_RUNS["tag push with the restricted variable"]
    )
    assert "the publish job runs" in published


def test_a_dispatch_input_overriding_the_restricted_variable_is_caught() -> None:
    text = mutate(workflow_text(), "vars.KRELLBOT_RELEASE_CHANNEL == 'restricted' && 'restricted' || ", "")
    published = published_by(text, RESTRICTED_RUNS["restricted variable over a prerelease dispatch"])
    assert len(published) == 3 and all("Upload archive and manifest" in item for item in published), published


def test_a_tag_push_step_is_caught() -> None:
    text = _insert_step(workflow_text(), "Tag the candidate\n        run: git push origin --tags")
    published = published_by(text, RESTRICTED_RUNS["dispatch with the restricted input"])
    assert published == [f"build {leg}: Tag the candidate: runs 'git push'" for leg in ("macos", "linux", "windows")]


# ---------------------------------------------------------------------------
# A publishing form the reader cannot classify fails the test, never passes it
# ---------------------------------------------------------------------------


def _run(script: str, *, condition: str = "", shell: str = "", env: dict[str, str] | None = None) -> str:
    """The keys of a step that runs ``script``, for _insert_step."""

    lines = [f"if: {condition}"] * bool(condition) + [f"shell: {shell}"] * bool(shell)
    lines += ["env:" + "".join(f"\n          {key}: {value}" for key, value in env.items())] if env else []
    return "".join(f"{line}\n        " for line in lines) + "run: |\n" + textwrap.indent(script, " " * 10)


_RESTRICTED_TAG_PUSH = RESTRICTED_RUNS["tag push with the restricted variable"]
_RESTRICTED_DISPATCH = RESTRICTED_RUNS["dispatch with the restricted input"]
_LEGS = ("macos", "linux", "windows")
_RELEASES = "repos/${GITHUB_REPOSITORY}/releases"
_API = "https://api.github.com/repos/${GITHUB_REPOSITORY}/releases"


@pytest.mark.parametrize(
    ("body", "why"),
    [
        pytest.param(
            _run(f'gh api -X POST "{_RELEASES}" -f tag_name=v1'), "runs 'gh api' as POST", id="gh api -X POST"
        ),
        pytest.param(
            _run(f'gh api "{_RELEASES}" -f tag_name="$GITHUB_REF_NAME"'),
            "runs 'gh api' as POST",
            id="gh api with a field",
        ),
        pytest.param(
            _run(f'gh api \\\n  --method=patch "{_RELEASES}/1" -F draft=false', shell="bash"),
            "runs 'gh api' as PATCH",
            id="gh api --method= on a continued line",
        ),
        pytest.param(_run(f'gh api "{_RELEASES}" --input release.json'), "runs 'gh api' as POST", id="gh api --input"),
        pytest.param(
            _run(f'gh api -X POST "{_RELEASES}" 2>/dev/null -f tag_name=v1'),
            "runs 'gh api' as POST",
            id="gh api with stderr redirected before a field",
        ),
        pytest.param(
            _run(f'gh api "{_RELEASES}" 2>&1 -f tag_name=v1 >> release.log'),
            "runs 'gh api' as POST",
            id="gh api with 2>&1 before a field and output appended",
        ),
        pytest.param(
            _run(f'curl -fsS "{_API}" 2>/dev/null -d tag_name=v1 | tee response.json'),
            "runs 'curl' as POST",
            id="curl with stderr redirected before a body, piped to tee",
        ),
        pytest.param(
            _run(f'gh api "{_RELEASES}" -f tag_name=v1  # never -X GET'),
            "runs 'gh api' as POST",
            id="gh api followed by a comment",
        ),
        pytest.param(
            _run(f'curl -fsS -H "Authorization: Bearer $GH_TOKEN" "{_API}" -d \'{{"tag_name": "v1"}}\''),
            "runs 'curl' as POST",
            id="curl -d to the GitHub API",
        ),
        pytest.param(_run(f'curl -fsSX DELETE "{_API}/1"'), "runs 'curl' as DELETE", id="curl -X among other options"),
        pytest.param(
            _run(f'curl --data-binary @artifacts/krellbot.zip "{_API}/1/assets"', shell="bash"),
            "runs 'curl' as POST",
            id="curl sending a body",
        ),
        pytest.param(_run(f"curl --json '{{}}' \"{_API}\""), "runs 'curl' as POST", id="curl --json"),
        pytest.param(_run(f'curl --expand-data x "{_API}"'), "runs 'curl' as POST", id="curl --expand-data"),
        pytest.param(
            _run(f'curl --upload-file artifacts/krellbot.zip "{_API}/1/assets"'),
            "runs 'curl' as PUT",
            id="curl --upload-file",
        ),
        pytest.param(_run(f'curl -T artifacts/krellbot.zip "{_API}/1/assets"'), "runs 'curl' as PUT", id="curl -T"),
        pytest.param(
            _run("# a comment ending in a backslash does not continue \\\ngh release create v1", shell="bash"),
            "runs 'gh release'",
            id="a command after a comment that ends in a backslash",
        ),
        pytest.param(
            _run("curl https://example.invalid/releases#latest -d tag_name=v1"),
            "runs 'curl' as POST",
            id="a # inside a URL is not a comment",
        ),
        pytest.param(
            _run(f'curl "{_API}" -H "X-Note: # not a comment" -d tag_name=v1'),
            "runs 'curl' as POST",
            id="a # inside quotes is not a comment",
        ),
        pytest.param(
            _run(f'curl.exe "{_API}" -H "X-Note: a`"b" -d tag_name=v1', shell="pwsh"),
            "runs 'curl' as POST",
            id="a PowerShell backtick escapes a quote",
        ),
        pytest.param(
            _run(f'curl.exe --fail `\n  --request POST "{_API}"', shell="pwsh"),
            "runs 'curl' as POST",
            id="curl.exe on a continued PowerShell line",
        ),
        pytest.param(
            "uses: actions/github-script@v7\n        with:\n          script: |\n"
            "            await github.rest.repos.createRelease({...context.repo, tag_name: 'v1'})",
            "uses actions/github-script@v7",
            id="actions/github-script",
        ),
        pytest.param(
            _run("gh release create v1", condition="contains(env.RELEASE_CHANNEL, 'restrict')"),
            "runs 'gh release'",
            id="a guard using contains() on text",
        ),
        pytest.param(
            _run("gh release create v1", condition="inputs.release_channel == ''"),
            "runs 'gh release'",
            id="a guard comparing a missing input with ''",
        ),
        pytest.param(
            _run("gh release create v1", condition="env.RELEASE_CHANNEL == 'restricted'", env={"GH_TOKEN": "unused"}),
            "runs 'gh release'",
            id="a guard on workflow env in a step with its own env",
        ),
        pytest.param(
            _run("gh release create v1", condition="env.KRELLBOT_VERSION == '0.9.7'", env={"GH_TOKEN": "unused"}),
            "runs 'gh release'",
            id="a guard on job env in a step with its own env",
        ),
    ],
)
def test_a_publishing_step_github_would_run_in_a_restricted_run_is_caught(body, why) -> None:
    published = published_by(_insert_step(workflow_text(), f"Publish\n        {body}"), _RESTRICTED_TAG_PUSH)
    assert published == [f"build {leg}: Publish: {why}" for leg in _LEGS]


_EXPANDS = "the shell may add arguments"


@pytest.mark.parametrize(
    ("body", "why"),
    [
        pytest.param(_run(f'gh api -X "$METHOD" "{_RELEASES}"'), _EXPANDS, id="gh api with the method in a variable"),
        pytest.param(_run(f'gh api "{_RELEASES}" -X'), "which method", id="gh api -X without a method"),
        pytest.param(_run("gh api $ARGUMENTS"), _EXPANDS, id="gh api with unquoted arguments"),
        pytest.param(_run(f'gh api -iX POST "{_RELEASES}"'), "-iX is not modelled", id="gh api options run together"),
        pytest.param(_run(f'gh api "{_RELEASES}'), "No closing quotation", id="an unclosed quote"),
        pytest.param(_run("gh workflow run publish.yml"), "publish.yml' publishes$", id="an unclassified gh command"),
        pytest.param(_run(f'curl -X "$METHOD" "{_API}"'), _EXPANDS, id="curl with the method in a variable"),
        pytest.param(
            _run("curl --config publish.curlrc"), "options from a file", id="curl reading options from a file"
        ),
        pytest.param("uses: example/upload-to-cdn@v1", "_NON_PUBLISHING_ACTION", id="an action that is not classified"),
        pytest.param(
            _run("gh release create v1", condition="github.ref_type == 'tag'"), "'ref_type'", id="an unknown property"
        ),
        pytest.param(
            _run("gh release create v1", condition="failure()"), r"failure\(\) is not modelled", id="a status function"
        ),
        pytest.param(_run("curl -K publish.curlrc"), "options from a file", id="curl -K"),
        pytest.param(_run(f'curl --data-bin body.bin "{_API}"'), "--data-bin is not", id="curl --data-bin"),
        pytest.param(_run(f"curl --jso '{{}}' \"{_API}\""), "--jso is not", id="curl --jso"),
        pytest.param(_run(f'curl --form-str a=b "{_API}"'), "--form-str is not", id="curl --form-str"),
        pytest.param(_run(f'curl --data-ur a=b "{_API}"'), "--data-ur is not", id="curl --data-ur"),
        pytest.param(_run(f'curl --upload-fil krellbot.zip "{_API}"'), "--upload-fil is not", id="curl --upload-fil"),
        pytest.param(
            _run(f'curl --insecure "{_API}"'), "--insecure is not .*add it to _CURL_OTHER", id="curl --insecure"
        ),
        pytest.param(_run("echo 'scp is not used'"), "'scp' publishes.*reword it", id="an unread client in echo text"),
        pytest.param(
            _run('echo "then gh release create v1"'),
            "'gh' is inside quotes: if this is only text, reword it",
            id="gh in echo text",
        ),
        pytest.param(_run(f'curl.exe @arguments "{_API}"', shell="pwsh"), _EXPANDS, id="curl.exe with splatting"),
        pytest.param(
            _run(f'curl -Method Post -Uri "{_API}"', shell="powershell"), "curl.exe", id="curl in Windows PowerShell"
        ),
        pytest.param(_run(f'curl ^\n  --request POST "{_API}"', shell="cmd"), "shell: cmd", id="shell: cmd"),
        pytest.param(_run("import urllib.request", shell="python"), "shell: python", id="shell: python"),
        pytest.param(_run("gh release create v1", shell="bash -e {0}"), r"shell: bash -e \{0\}", id="a custom shell"),
        *[
            pytest.param(_run(script), f"{client!r} publishes", id=f"{script.split(' ', 1)[0]} ({why})")
            for client, script, why in (
                ("wget", f'wget --post-data=x "{_API}"', "an unread client"),
                ("Invoke-RestMethod", f'Invoke-RestMethod -Method Post -Uri "{_API}"', "an unread client"),
                ("invoke-restmethod", f'invoke-restmethod -Method Post -Uri "{_API}"', "PowerShell ignores case"),
                ("Invoke-WebRequest", f'Invoke-WebRequest -Method Post -Uri "{_API}"', "an unread client"),
                ("irm", f'irm -Method Post "{_API}"', "an unread client"),
                ("iwr", f'iwr -Me Post "{_API}"', "an unread client"),
                ("http", f'http POST "{_API}" tag_name=v1', "httpie"),
                ("https", f'https POST "{_API}" tag_name=v1', "httpie"),
                ("twine", "twine upload dist/*", "an unread client"),
                ("npm", "npm publish --access public", "an unread client"),
                ("npm", "npm --prefix frontend publish", "publish after an option"),
                ("uv", "uv publish dist/*", "an unread client"),
                ("aws", "aws s3 cp artifacts/krellbot.zip s3://releases/", "an unread client"),
                ("aws", "aws s3api put-object --bucket releases --key krellbot.zip", "s3api"),
                ("gsutil", "gsutil cp artifacts/krellbot.zip gs://releases/", "an unread client"),
                ("scp", "scp artifacts/krellbot.zip releases.example.com:", "an unread client"),
                ("rsync", "rsync -a artifacts/ releases.example.com:krellbot/", "an unread client"),
            )
        ],
    ],
)
def test_a_step_the_reader_cannot_classify_fails_loudly(body, why) -> None:
    with pytest.raises(Unmodelled, match=why):
        published_by(_insert_step(workflow_text(), f"Publish\n        {body}"), _RESTRICTED_TAG_PUSH)


@pytest.mark.parametrize(
    "script",
    [
        f"gh api --paginate \"{_RELEASES}/1/assets\" --jq '.[].name'",
        f'gh api -X GET "{_RELEASES}" -f per_page=100',
        f'curl -fsSL -H "Accept: application/vnd.github+json" "{_API}/latest"',
        f'gh api "{_RELEASES}/latest" >> releases.json',
        f'gh api "{_RELEASES}" 2>&1 | tee releases.log',
        *[
            pytest.param(f'curl {options} "{_API}/latest"', id=f"curl {family}")
            for family, options in (
                ("retries", "--retry 3 --retry-delay 2 --retry-max-time 30 --retry-all-errors --retry-connrefused"),
                ("quiet output", "--no-progress-meter --silent -s --show-error -S --fail -f --fail-with-body"),
                ("protocols", "--proto =https --proto-redir =https"),
                ("TLS versions", "--tlsv1.2 --tlsv1.3 --tls-max 1.3"),
                ("HTTP versions", "--http1.1 --http2"),
                ("limits and redirects", "--connect-timeout 5 --max-time 30 --max-redirs 3 --location -L"),
                ("output files", "--output latest.json -o latest.json --remote-name -O"),
                ("a HEAD request", "--head -I"),
                (
                    "headers and reporting",
                    (
                        "--compressed --user-agent krellbot -A krellbot --header 'Accept: application/json'"
                        " -H 'X-GitHub-Api-Version: 2022-11-28' --write-out '%{http_code}' -w '%{size_download}'"
                    ),
                ),
            )
        ],
    ],
)
def test_reading_the_github_api_is_not_publishing(script) -> None:
    assert publishing({"name": "Read", "run": script}) == []


@pytest.mark.parametrize(
    ("script", "shell"),
    [
        pytest.param("# uses rsync later", "bash", id="rsync in a comment"),
        pytest.param("# serve the shell over http on loopback", "bash", id="http in a comment"),
        pytest.param("# Windows runners have no wget", "pwsh", id="wget in a PowerShell comment"),
        pytest.param("uv sync --frozen  # do not run gh release here", "bash", id="gh release in a trailing comment"),
        pytest.param("npm ci --prefix frontend # do not run gh release here", "pwsh", id="in a PowerShell comment"),
        pytest.param("echo ready;# curl -d x https://example.invalid", "bash", id="a comment after ;"),
        pytest.param("echo one \\\n# curl -d x https://example.invalid", "bash", id="a comment after a continuation"),
    ],
)
def test_a_shell_comment_is_not_read(script, shell) -> None:
    assert publishing({"name": "Note", "run": script, "shell": shell}) == []


# ---------------------------------------------------------------------------
# A run step is read in the shell GitHub runs it in
# ---------------------------------------------------------------------------

_CONTINUED_POST = f'curl.exe --fail `\n  --request POST "{_API}"'


def _job_defaults(shell: str):
    anchor = "    runs-on: ${{ matrix.os }}\n"
    return lambda text: mutate(text, anchor, f"{anchor}    defaults:\n      run:\n        shell: {shell}\n")


def _workflow_defaults(shell: str):
    return lambda text: mutate(text, "\njobs:\n", f"\ndefaults:\n  run:\n    shell: {shell}\n\njobs:\n")


@pytest.mark.parametrize(
    ("edits", "shell", "legs"),
    [
        pytest.param([], "", ["windows"], id="no shell: pwsh on the Windows runner, bash elsewhere"),
        pytest.param([_job_defaults("pwsh")], "", _LEGS, id="the job's defaults.run.shell"),
        pytest.param([_workflow_defaults("pwsh")], "", _LEGS, id="the workflow's defaults.run.shell"),
        pytest.param(
            [_workflow_defaults("sh"), _job_defaults("pwsh")], "", _LEGS, id="the job's defaults before the workflow's"
        ),
        pytest.param([_job_defaults("bash")], "pwsh", _LEGS, id="the step's shell before the job's defaults"),
    ],
)
def test_a_run_step_is_read_in_the_shell_github_would_pick(edits, shell, legs) -> None:
    text = workflow_text()
    for edit in edits:
        text = edit(text)
    published = published_by(
        _insert_step(text, f"Publish\n        {_run(_CONTINUED_POST, shell=shell)}"), _RESTRICTED_TAG_PUSH
    )
    assert published == [f"build {leg}: Publish: runs 'curl' as POST" for leg in legs]


@pytest.mark.parametrize(
    ("edit", "why"),
    [
        pytest.param(_workflow_defaults("cmd"), "shell: cmd", id="the workflow's defaults.run.shell is cmd"),
        pytest.param(
            lambda text: mutate(text, "    runs-on: ${{ matrix.os }}\n", "    runs-on: [self-hosted, linux]\n"),
            "runs-on",
            id="a runner whose default shell is unknown",
        ),
        pytest.param(
            lambda text: mutate(text, "\njobs:\n", "\ndefaults: {run: {shell: bash}}\n\njobs:\n"),
            "cannot read defaults",
            id="defaults written inline",
        ),
    ],
)
def test_a_shell_the_reader_cannot_tell_fails_loudly(edit, why) -> None:
    with pytest.raises(Unmodelled, match=why):
        published_by(edit(workflow_text()), _RESTRICTED_TAG_PUSH)


# ---------------------------------------------------------------------------
# What a step's if: can read
# ---------------------------------------------------------------------------

_ATTACH_ASSETS = _run("gh release upload v1 artifacts/krellbot.zip", condition="inputs.attach_assets")


def _declare_input(text: str, name: str, settings: list[str]) -> str:
    return mutate(
        text, "    inputs:\n", f"    inputs:\n      {name}:\n" + "".join(f"        {line}\n" for line in settings)
    )


@pytest.mark.parametrize(("default", "legs"), [("true", _LEGS), ("false", ())])
def test_a_dispatch_input_left_at_its_declared_default_guards_as_that_default(default, legs) -> None:
    text = _declare_input(workflow_text(), "attach_assets", ["type: boolean", f"default: {default}"])
    published = published_by(_insert_step(text, f"Publish\n        {_ATTACH_ASSETS}"), _RESTRICTED_DISPATCH)
    assert published == [f"build {leg}: Publish: runs 'gh release'" for leg in legs]


@pytest.mark.parametrize(
    "declared", [pytest.param(["type: boolean"], id="declared without a default"), pytest.param(None, id="undeclared")]
)
def test_a_dispatch_input_neither_given_nor_defaulted_fails_loudly(declared) -> None:
    text = workflow_text() if declared is None else _declare_input(workflow_text(), "attach_assets", declared)
    with pytest.raises(Unmodelled, match="'attach_assets'"):
        published_by(_insert_step(text, f"Publish\n        {_ATTACH_ASSETS}"), _RESTRICTED_DISPATCH)


def test_a_step_whose_own_env_sets_what_its_if_reads_fails_loudly() -> None:
    body = _run(
        "gh release create v1", condition="env.RELEASE_CHANNEL == 'prerelease'", env={"RELEASE_CHANNEL": "prerelease"}
    )
    with pytest.raises(Unmodelled, match="own env: sets RELEASE_CHANNEL.*drop or rename"):
        published_by(_insert_step(workflow_text(), f"Publish\n        {body}"), _RESTRICTED_TAG_PUSH)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_run('echo "RELEASE_CHANNEL=prerelease" >> "$GITHUB_ENV"'), id="bash"),
        pytest.param(
            _run('Add-Content -Path $env:GITHUB_ENV -Value "RELEASE_CHANNEL=prerelease"', shell="pwsh"), id="pwsh"
        ),
        pytest.param(
            _run('Add-Content -Path $env:github_env -Value "RELEASE_CHANNEL=prerelease"', shell="pwsh"),
            id="pwsh in lower case",
        ),
    ],
)
def test_a_step_writing_the_runner_env_file_fails_loudly(body) -> None:
    text = _insert_step(workflow_text(), f"Switch the channel\n        {body}")
    with pytest.raises(Unmodelled, match="workflow and job env: only.*extend simulate"):
        published_by(text, _RESTRICTED_TAG_PUSH)


@pytest.mark.parametrize("variable", ["GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"])
def test_a_step_writing_outputs_or_the_summary_is_still_simulated(variable) -> None:
    report = _run(f'echo checked=true >> "${variable}"')
    text = _insert_step(workflow_text(), f"Report\n        {report}")
    assert published_by(text, _RESTRICTED_TAG_PUSH) == []
