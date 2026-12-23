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
import math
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
# GitHub expressions, evaluated as the Actions runner evaluates them, to work
# out what a run takes. A form this reader does not model raises Unmodelled:
# a guess could read a publishing step as skipped.
# ---------------------------------------------------------------------------


class Unmodelled(Exception):
    """A workflow form these readers do not model. The test fails rather than guess."""


class _Partial(dict):
    """An object the simulation knows only in part: a key it lacks is unknown, not missing."""


def _partial(value):
    return _Partial({key: _partial(item) for key, item in value.items()}) if isinstance(value, dict) else value


def _kind(value) -> str:
    if value is None:
        return "null"
    for kind, types in (("boolean", bool), ("number", (int, float)), ("string", str), ("array", list)):
        if isinstance(value, types):
            return kind
    return "object"


def _number(value) -> float:
    """GitHub's conversion to a number: null 0, booleans 1 or 0, text parsed (blank is 0), else NaN."""

    if _kind(value) in ("array", "object"):
        return math.nan
    if not isinstance(value, str):
        return float(value or 0)
    text = value.strip()
    if text.startswith(("0x", "0o")):
        raise Unmodelled(f"the number {value!r} is not modelled")
    if re.fullmatch(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
        return float(text)
    return {"": 0.0, "Infinity": math.inf, "-Infinity": -math.inf}.get(text, math.nan)


def _text(value) -> str:
    """GitHub's conversion to text, as contains(), startsWith(), fromJSON() and ``${{ }}`` use it."""

    kind = _kind(value)
    if kind in ("array", "object"):
        raise Unmodelled(f"an {kind} as text is not modelled")
    if kind == "number":
        if math.isnan(value) or math.isinf(value):
            return "NaN" if math.isnan(value) else "Infinity" if value > 0 else "-Infinity"
        return format(value, ".15G")
    if kind == "boolean":
        return "true" if value else "false"
    return value or ""


def _truthy(value) -> bool:
    """GitHub's falsy values are false, 0, NaN, '' and null; every array and object is truthy."""

    if _kind(value) in ("array", "object"):
        return True
    return bool(value) and not (isinstance(value, float) and math.isnan(value))


def _coerce(left, right):
    """Bring two values to one kind as GitHub's == does: like JavaScript, but arrays and objects stay as they are."""

    kinds = _kind(left), _kind(right)
    if kinds == ("number", "string"):
        return left, _number(right)
    if kinds == ("string", "number"):
        return _number(left), right
    if kinds[0] != kinds[1] and kinds[0] in ("null", "boolean"):
        return _coerce(_number(left), right)
    if kinds[0] != kinds[1] and kinds[1] in ("null", "boolean"):
        return _coerce(left, _number(right))
    return left, right


def _equal(left, right) -> bool:
    """GitHub's ==: null == '' == 0 == false, text compared ignoring case, arrays and objects by identity."""

    left, right = _coerce(left, right)
    if _kind(left) != _kind(right):
        return False
    if isinstance(left, str):
        return left.casefold() == right.casefold()
    return left is right if isinstance(left, (list, dict)) else left == right


def _contains(haystack, needle) -> bool:
    """An array holds an equal item; any other primitive, read as text, holds the needle ignoring case."""

    if _kind(haystack) == "array":
        return any(_equal(needle, item) for item in haystack)
    if {_kind(haystack), _kind(needle)} & {"array", "object"}:
        return False
    return _text(needle).casefold() in _text(haystack).casefold()


def _starts_with(text, prefix) -> bool:
    if {_kind(text), _kind(prefix)} & {"array", "object"}:
        return False
    return _text(text).casefold().startswith(_text(prefix).casefold())


# By lower-cased name, as GitHub matches function names ignoring case: (arity, function).
# success(), failure() and cancelled() depend on how earlier steps ended, which simulate() does not model.
_FUNCTIONS = {
    "always": (0, lambda: True),
    "contains": (2, _contains),
    "startswith": (2, _starts_with),
    "fromjson": (1, lambda text: json.loads(_text(text))),
}
_LITERALS = {"true": True, "false": False, "null": None, "NaN": math.nan, "Infinity": math.inf}
_LEXEME = re.compile(
    r"\s*(?:'(?P<text>(?:[^']|'')*)'"
    r"|(?P<number>[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)(?![\w.])"
    r"|(?P<operator>==|!=|<=|>=|&&|\|\||[!<>()\[\].,*])"
    r"|(?P<word>[A-Za-z_][A-Za-z0-9_-]*))"
)


def _dereference(value, key: str):
    """``value.key`` as GitHub reads it: null off anything but an object, and null for a key it lacks."""

    if not isinstance(value, dict):
        return None
    if key in value:
        return value[key]
    if isinstance(value, _Partial) or any(name.casefold() == key.casefold() for name in value):
        raise Unmodelled(f"the simulation does not know what {key!r} holds here")
    return None


def _either(left, right):
    def run(contexts):
        value = left(contexts)
        return value if _truthy(value) else right(contexts)

    return run


def _both(left, right):
    def run(contexts):
        value = left(contexts)
        return right(contexts) if _truthy(value) else value

    return run


class _Expression:
    """One expression, parsed in GitHub's precedence: || below && below == and != below ! below . and calls.

    A form it does not model raises Unmodelled while parsing. Calling it evaluates it as the runner
    does, short-circuits included; an unknown context or property raises when evaluation reaches it.
    """

    def __init__(self, source: str):
        self.source, self.tokens, self.position = source, [], 0
        position, source = 0, source.strip()
        while position < len(source):
            match = _LEXEME.match(source, position)
            if match is None:
                raise self._unmodelled(f"{source[position:]!r} is not modelled")
            position, kind = match.end(), match.lastgroup
            if kind in ("text", "number"):
                self.tokens.append(("value", match[kind].replace("''", "'") if kind == "text" else float(match[kind])))
            else:
                self.tokens.append((kind, match[kind]))
        self.run = self._or()
        if self.position < len(self.tokens):
            raise self._unmodelled(f"{self.tokens[self.position][1]!r} is not modelled there")

    def __call__(self, contexts: dict):
        try:
            return self.run(_Partial(contexts))
        except Unmodelled as error:
            raise self._unmodelled(str(error)) from None

    def _unmodelled(self, why: str) -> Unmodelled:
        return Unmodelled(f"cannot evaluate {self.source!r}: {why}")

    def _take(self, *operators: str):
        """The next token, if there is one and it is one of ``operators`` (when any are given)."""

        token = self.tokens[self.position] if self.position < len(self.tokens) else None
        if token is None or (operators and token not in [("operator", operator) for operator in operators]):
            return None
        self.position += 1
        return token

    def _or(self):
        operand = self._and()
        while self._take("||"):
            operand = _either(operand, self._and())
        return operand

    def _and(self):
        operand = self._comparison()
        while self._take("&&"):
            operand = _both(operand, self._comparison())
        return operand

    def _comparison(self):
        operand = self._not()
        while token := self._take("==", "!=", "<", "<=", ">", ">="):
            if token[1] not in ("==", "!="):
                raise self._unmodelled(f"the operator {token[1]} is not modelled")
            operand = self._compare(operand, self._not(), token[1] == "==")
        return operand

    @staticmethod
    def _compare(left, right, same: bool):
        return lambda contexts: _equal(left(contexts), right(contexts)) is same

    def _not(self):
        if not self._take("!"):
            return self._dereferences()
        operand = self._not()
        return lambda contexts: not _truthy(operand(contexts))

    def _dereferences(self):
        operand = self._primary()
        while token := self._take(".", "["):
            name = self._take() if token[1] == "." else None
            if name is None or name[0] != "word":
                raise self._unmodelled("indexing with [] or .* is not modelled")
            operand = self._property(operand, name[1])
        return operand

    @staticmethod
    def _property(parent, key: str):
        return lambda contexts: _dereference(parent(contexts), key)

    def _primary(self):
        kind, value = self._take() or ("end", "the end")
        if kind == "value" or (kind == "word" and value in _LITERALS):
            literal = _LITERALS[value] if kind == "word" else value
            return lambda contexts: literal
        if (kind, value) == ("operator", "("):
            inner = self._or()
            if not self._take(")"):
                raise self._unmodelled("an unclosed ( is not modelled")
            return inner
        if kind != "word":
            raise self._unmodelled(f"{value!r} is not modelled there")
        if not self._take("("):
            return self._property(lambda contexts: contexts, value)
        if value.casefold() not in _FUNCTIONS:
            raise self._unmodelled(f"the function {value}() is not modelled")
        arity, function = _FUNCTIONS[value.casefold()]
        arguments = [] if self._take(")") else [self._or()]
        while arguments and not self._take(")"):
            if not self._take(","):
                raise self._unmodelled(f"an unclosed {value}( is not modelled")
            arguments.append(self._or())
        if len(arguments) != arity:
            raise self._unmodelled(f"{value}() takes {arity} arguments")
        return lambda contexts: function(*(argument(contexts) for argument in arguments))


def evaluate(expression: str, contexts: dict):
    """Evaluate an ``if:`` condition or a ``${{ }}`` body as GitHub does. ``${{ }}`` around it is optional."""

    expression = expression.strip()
    if expression.startswith("${{") and expression.endswith("}}"):
        expression = expression[3:-2]
    return _Expression(expression)(contexts)


def render(value: str, contexts: dict) -> str:
    return re.sub(r"\$\{\{(.*?)\}\}", lambda match: _text(evaluate(match[1], contexts)), value)


SIGNING_REQUESTED = {"signing": {"outputs": {"requested": "true"}}}


def _dispatch_inputs(text: str, given: dict) -> _Partial:
    """A dispatch's inputs: those given, and the declared default of each other input. Any other is unknown."""

    declared = keys(keys(keys(text, 0).get("on", ""), 0).get("workflow_dispatch", ""), 0).get("inputs", "")
    inputs = {}
    for name, block in keys(declared, 0).items():
        settings = keys(block, 0)
        if "default" not in settings:
            continue
        default, kind = settings["default"], settings.get("type", "string")
        if kind == "boolean" and default not in ("true", "false"):
            raise Unmodelled(f"cannot read the default of the boolean input {name}: {default}")
        inputs[name] = default == "true" if kind == "boolean" else _number(default) if kind == "number" else default
    return _Partial({**inputs, **given})


def _step_runs(step: dict[str, str], context: dict) -> bool:
    """Whether a step's ``if:`` holds. Its own ``env:`` is not merged into the env it reads.

    The env context a step's own ``if:`` sees is taken to hold workflow and job env only, which
    nothing here has verified, so an ``if:`` reading a key the same step's ``env:`` sets raises.
    """

    if "if" not in step:
        return True
    read = re.findall(r"(?<![\w.])env\s*\.\s*([A-Za-z_][\w-]*)", step["if"], flags=re.IGNORECASE)
    if read and step.get("env", "").strip():
        own = {key.casefold() for key in keys(step["env"], 0)}
        if not own:
            raise Unmodelled(f"cannot read env: {step['env']}")
        for key in read:
            if key.casefold() in own:
                raise Unmodelled(
                    f"cannot evaluate {step['if']!r}: the step's own env: sets {key}, and whether a step's"
                    f" env applies to its own if: is not modelled; drop or rename the step-level {key} so the"
                    " if: reads the workflow or job env"
                )
    return _truthy(evaluate(step["if"], context))


# A step that names the runner env file can change env for the steps after it.
_ENV_FILE = re.compile(r"(?<!\w)GITHUB_ENV(?!\w)", re.IGNORECASE)


def simulate(text: str, *, event: str, ref: str, inputs=None, variables=None) -> dict[str, list]:
    """For each job a run takes: each matrix leg with the steps it runs, every step succeeding.

    The ``github`` and ``steps`` contexts are known only in part, so reading a property they do
    not hold raises Unmodelled. A dispatch's ``inputs`` hold the inputs given and the declared
    defaults of the rest, so reading any other input raises too; other events have no inputs, so
    an input reads as null. ``vars``, ``matrix`` and ``env`` are known whole, so a property
    missing from them is null, as on GitHub. ``env`` holds the workflow and job ``env:`` only, so
    a run script that names ``GITHUB_ENV`` raises.
    """

    for name, job in jobs(text).items():
        for step in steps(job):
            if _ENV_FILE.search(step.get("run", "")):
                raise Unmodelled(
                    f"cannot simulate {name} step {step.get('name') or step.get('uses')!r}: it names GITHUB_ENV, and"
                    " this reader models env as the workflow and job env: only; to let a step write the runner env"
                    " file, extend simulate to apply the write first"
                )

    base = {
        "github": _partial({"event_name": event, "ref": ref, "ref_name": ref.rsplit("/", 1)[-1], "sha": COMMIT}),
        "inputs": _dispatch_inputs(text, inputs or {}) if event == "workflow_dispatch" else inputs or {},
        "vars": variables or {},
    }
    workflow_env = {key: render(value, base) for key, value in keys(keys(text, 0)["env"], 0).items()}
    taken: dict[str, list] = {}
    for name, job in jobs(text).items():
        settings = keys(job, 4)
        if settings.get("needs", name) not in (name, *taken):  # each job here needs at most one other
            continue
        if "if" in settings and not _truthy(evaluate(settings["if"], base)):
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
            context = {**base, "matrix": leg, "steps": _partial(SIGNING_REQUESTED)}
            job_env = {key: render(value, context) for key, value in keys(settings.get("env", ""), 0).items()}
            context["env"] = {**workflow_env, **job_env}
            taken[name].append((leg, [step for step in steps(job) if _step_runs(step, context)]))
    return taken


CONTEXTS = {"github": _partial({"ref": "refs/tags/v1.0.0"}), "inputs": {}, "vars": {"CHANNEL": "Restricted"}}


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("contains('Restricted build', 'RESTRICT')", True),
        ("contains(vars.CHANNEL, 'strict')", True),
        ("contains(vars.CHANNEL, 'prerelease')", False),
        ("contains(true, 'RU')", True),
        ("contains(fromJSON('[\"prerelease\", \"ga\"]'), 'GA')", True),
        ("contains(fromJSON('[\"prerelease\", \"ga\"]'), 'pre')", False),
        ("startsWith(github.ref, 'REFS/TAGS/')", True),
    ],
)
def test_contains_finds_text_in_text_ignoring_case_and_items_in_arrays(expression, expected) -> None:
    assert evaluate(expression, CONTEXTS) is expected


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("null == ''", True),
        ("inputs.release_channel == ''", True),
        ("vars.UNSET == 0", True),
        ("null == false", True),
        ("'' == false", True),
        ("null != ''", False),
        ("null == 'null'", False),
        ("'1' == 1", True),
        ("'one' == 0", False),
        ("true == 1", True),
        ("vars.CHANNEL == 'restricted'", True),
        ("fromJSON('[]') == fromJSON('[]')", False),
        ("NaN == NaN", False),
        ("!'x' == true", False),
        ("vars.UNSET || inputs.release_channel || 'prerelease'", "prerelease"),
        ("vars.CHANNEL == 'restricted' && 'restricted' || 'prerelease'", "restricted"),
        ("fromJSON('[]') && 'an empty array is true'", "an empty array is true"),
        ("0 || NaN || '' || null", None),
    ],
)
def test_comparison_and_truth_coerce_as_on_github_so_null_equals_empty_text(expression, expected) -> None:
    result = evaluate(expression, CONTEXTS)
    assert (result, type(result)) == (expected, type(expected))


@pytest.mark.parametrize(
    ("expression", "why"),
    [
        ("failure()", r"failure\(\) is not modelled"),
        ("success() && vars.CHANNEL != 'restricted'", r"success\(\) is not modelled"),
        ("endsWith(github.ref, '-rc.1')", r"endsWith\(\) is not modelled"),
        ("hashFiles('uv.lock') != ''", r"hashFiles\(\) is not modelled"),
        ("format('{0}', vars.CHANNEL) == 'restricted'", r"format\(\) is not modelled"),
        ("github.ref > 'refs/tags/v1'", "operator > is not modelled"),
        ("vars['CHANNEL'] == 'restricted'", "indexing"),
        ("github.ref_type == 'tag'", "'ref_type'"),
        ("github.event.release.prerelease", "'event'"),
        ("needs.build.result == 'success'", "'needs'"),
        ("secrets.GITHUB_TOKEN != ''", "'secrets'"),
        ("vars.channel == 'restricted'", "'channel'"),
        ("0x10 == 16", "'0x10 == 16' is not modelled"),
        ("${{ github.ref }} == 'refs/tags/v1.0.0'", r"\$\{\{ github\.ref \}\} == 'refs/tags/v1\.0\.0'\" is not"),
    ],
)
def test_an_unmodelled_if_expression_fails_loudly(expression, why) -> None:
    with pytest.raises(Unmodelled, match=why):
        evaluate(expression, CONTEXTS)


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
